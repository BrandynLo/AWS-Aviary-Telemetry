import argparse
import json
import logging
import signal
import ssl
import threading
import time

from backend.telemetry import SOURCES, payload, simulated


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", choices=SOURCES, default="simulated")
    parser.add_argument("--scenario", choices=("normal", "demo"), default="normal")
    parser.add_argument("--interval", type=int, default=60)
    parser.add_argument("--count", type=int, default=0, help="zero runs continuously")
    parser.add_argument("--gpio", type=int, default=4, help="BCM pin number")
    parser.add_argument("--endpoint")
    parser.add_argument("--device-id", default="aviary-environment")
    parser.add_argument("--ca")
    parser.add_argument("--cert")
    parser.add_argument("--key")
    args = parser.parse_args()
    if args.interval < 2 or args.count < 0:
        parser.error("interval must be at least 2 seconds and count cannot be negative")
    mqtt_options = (args.endpoint, args.ca, args.cert, args.key)
    if any(mqtt_options) and not all(mqtt_options):
        parser.error("MQTT requires endpoint, CA, certificate and key together")
    if args.source != "simulated" and args.scenario != "normal":
        parser.error("demo scenario requires simulated readings")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    stop = threading.Event()
    ready = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    sensor = None
    client = None
    try:
        if args.source != "simulated":
            import adafruit_dht
            import board

            driver = {"dht11": adafruit_dht.DHT11, "dht22": adafruit_dht.DHT22}[args.source]
            sensor = driver(getattr(board, f"D{args.gpio}"), use_pulseio=False)
        if args.endpoint:
            import paho.mqtt.client as mqtt

            def connected(client, userdata, flags, reason_code, properties):
                if reason_code.is_failure:
                    logging.error("MQTT connection rejected: %s", reason_code)
                else:
                    ready.set()

            def disconnected(client, userdata, flags, reason_code, properties):
                ready.clear()

            context = ssl.create_default_context(cafile=args.ca)
            context.load_cert_chain(args.cert, args.key)
            client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=args.device_id)
            client.on_connect = connected
            client.on_disconnect = disconnected
            client.tls_set_context(context)
            client.max_queued_messages_set(4)
            client.connect_async(args.endpoint, 8883, keepalive=60)
            client.loop_start()

        index = 0
        missed = 0
        while not stop.is_set() and (not args.count or index < args.count):
            stamp = int(time.time())
            if sensor is None:
                event = simulated(stamp, index, args.scenario)
            else:
                try:
                    event = payload(args.source, stamp, sensor.temperature, sensor.humidity)
                except RuntimeError as error:
                    logging.warning("%s read failed: %s", args.source.upper(), error)
                    event = payload(args.source, stamp)
            message = json.dumps(event, allow_nan=False)
            if client:
                if ready.wait(timeout=8):
                    info = client.publish(f"aviary/{args.device_id}/telemetry", message, qos=1)
                    try:
                        info.wait_for_publish(timeout=8)
                    except RuntimeError:
                        logging.warning("MQTT publish was not acknowledged")
                        missed += 1
                    else:
                        if info.is_published():
                            logging.info("Published %s", message)
                        else:
                            logging.warning("Timed out waiting for MQTT acknowledgement")
                            missed += 1
                else:
                    logging.warning("MQTT offline for this sample")
                    missed += 1
            else:
                print(message, flush=True)
            index += 1
            if not args.count or index < args.count:
                stop.wait(args.interval)
        return int(bool(args.count and missed))
    finally:
        if client:
            client.disconnect()
            client.loop_stop()
        if sensor is not None:
            sensor.exit()


if __name__ == "__main__":
    raise SystemExit(main())
