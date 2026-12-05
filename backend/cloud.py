import json
import os
import time

import boto3
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import ClientError

from telemetry import SOURCES, evaluate, metric, validate

serializer = TypeSerializer()
deserializer = TypeDeserializer()


def encode(item):
    return {key: serializer.serialize(value) for key, value in item.items()}


def decode(item):
    return {key: deserializer.deserialize(value) for key, value in item.items()}


class DynamoStore:
    def __init__(self, name, session=None):
        self.name = name
        self.client = (session or boto3.Session()).client("dynamodb")

    def state(self, source):
        result = self.client.get_item(TableName=self.name, ConsistentRead=True,
                                      Key=encode({"pk": source, "sk": "STATE"}))
        return decode(result.get("Item", {}))

    def commit(self, source, version, state, reading, alerts):
        state_put = {
            "TableName": self.name,
            "Item": encode({**state, "pk": source, "sk": "STATE"}),
            "ConditionExpression": "attribute_not_exists(pk)" if version == 0 else "#v = :old",
        }
        if version:
            state_put["ExpressionAttributeNames"] = {"#v": "version"}
            state_put["ExpressionAttributeValues"] = encode({":old": version})
        records = alerts + ([reading] if reading else [])
        writes = [{"Put": state_put}]
        for record in records:
            writes.append({"Put": {"TableName": self.name, "Item": encode({**record, "pk": source}),
                                   "ConditionExpression": "attribute_not_exists(pk)"}})
        try:
            self.client.transact_write_items(TransactItems=writes)
            return True
        except ClientError as error:
            reasons = error.response.get("CancellationReasons", [])
            code = error.response["Error"]["Code"]
            if code == "TransactionConflictException" or (
                code == "TransactionCanceledException" and any(
                    reason.get("Code") in ("ConditionalCheckFailed", "TransactionConflict")
                    for reason in reasons
                )
            ):
                return False
            raise


def ingest(event, context):
    now = int(time.time())
    limits = {key: int(os.environ[key.upper()]) for key in (
        "temp_min", "temp_max", "humidity_min", "humidity_max", "failure_count", "stale_seconds")}
    store = DynamoStore(os.environ["TABLE_NAME"])
    if event.get("source") == "aws.events" and event.get("detail-type") == "Scheduled Event":
        source = os.environ["WATCH_SOURCE"]
        sample = None
    else:
        try:
            sample = validate(event, now)
        except ValueError as error:
            print(json.dumps({"event": "rejected_telemetry", "reason": str(error)}))
            source = event.get("source")
            metric("RejectedTelemetry", source if source in SOURCES else "unknown")
            return
        source = sample["source"]
    alerts = evaluate(store, source, now, limits, sample)
    if alerts is not None and sample:
        metric("AcceptedTelemetry" if sample["status"] == "ok" else "SensorReadError", source)
    for alert in alerts or []:
        metric("AlertOpened" if alert["status"] == "opened" else "AlertCleared", source)


def notify(event, context):
    sns = boto3.client("sns")
    for record in event["Records"]:
        item = decode(record["dynamodb"]["NewImage"])
        label = item["condition"].replace("_", " ")
        sns.publish(
            TopicArn=os.environ["ALERT_TOPIC"],
            Subject=f"Aviary ({item['pk']}): {label} {item['status']}",
            Message=json.dumps({"source": item["pk"], "condition": item["condition"],
                                "status": item["status"], "event_id": item["sk"],
                                "observed_at": int(item["observed_at"])}, indent=2),
        )
