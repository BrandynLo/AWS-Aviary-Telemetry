# Aviary Environmental Telemetry

I built this to check the temperature and humidity near my birdhouse and get an email when the readings go out of range or the Raspberry Pi stops reporting. The Pi sends a reading to AWS about once a minute. I can open the dashboard on my desktop to see the latest values, look back at the sensor history, and check when an alert opened or cleared.

The DHT22 I first tried didn't give me usable readings. I switched to a BOJACK DHT11, tested it directly on GPIO4, and verified that its readings made it into DynamoDB and onto the dashboard. The publisher also supports a DHT22 and a simulator.

![Aviary dashboard displaying real DHT11 temperature, relative humidity, and opened and cleared missing-telemetry alerts](docs/images/dashboard-alert-history.webp)

*My 24-hour DHT11 view. The alert history shows when readings stopped coming in and when they resumed.*

## How the reading gets to the dashboard

```mermaid
flowchart TD
    Pi["Raspberry Pi 5 publisher"] -->|MQTT over TLS| IoT["AWS IoT Core"]
    IoT --> Ingest["Ingestion Lambda"]
    Watch["EventBridge schedule"] --> Ingest
    Ingest --> DB["DynamoDB"]
    DB --> Dashboard["Local dashboard"]
    DB -->|Alert records via DynamoDB Streams| Notify["Notification Lambda"]
    Notify --> SNS["Amazon SNS email"]
    CW["CloudWatch Lambda error alarm"] --> SNS
```

The Pi publishes to `aviary/<device-id>/telemetry`. Lambda validates the reading and updates DynamoDB. An EventBridge schedule checks for missing telemetry every minute. CloudWatch records ingestion and notification logs, and a separate CloudWatch alarm watches for Lambda errors. The dashboard reads DynamoDB from a local Python server and refreshes every minute. Only environmental readings and sensor status are sent from the Pi.

## Try the dashboard without AWS

With Python 3.10 or later, open a terminal in the telemetry source folder and run:

```bash
python3 publisher.py --source simulated --count 3 --interval 2
python3 dashboard_server.py
```

On Windows, use `py -3.12` in place of `python3` if you're using the Python launcher. Open [127.0.0.1:8787](http://127.0.0.1:8787/). **Simulator** shows a built-in replay with sample readings and alerts for out-of-range measurements, failed reads, and a reporting gap. The first command prints example readings to the terminal. The dashboard generates its own replay.

## Hardware and wiring

I used a Raspberry Pi 5 running Raspberry Pi OS, a BOJACK DHT11 module, a small breadboard, and jumper wires. Shut down the Pi and unplug it before moving wires. Use the labels on the sensor board to find each terminal.

| DHT11 terminal | Raspberry Pi 5 header | Signal |
| --- | --- | --- |
| `+` | Physical pin **1** | 3.3 V |
| `OUT` | Physical pin **7** | BCM GPIO4 |
| `−` | Physical pin **14** | GND |

![Pi 5 header map highlighting pin 1 for power, pin 7 for GPIO4 data, and pin 14 for ground](docs/images/pi5-dht-wiring.png)

The publisher's `--gpio 4` means **BCM GPIO4**, which is **physical pin 7**. The `pinout` command on Raspberry Pi OS shows the full header.

<details>
<summary>Wiring a bare four-pin DHT22</summary>

![My original DHT22 module on the bench with its red power LED lit](docs/images/dht22-bench-test.png)

*The DHT22 module I tried first. Its power LED came on, but I couldn’t get usable readings.*

Use the same Pi connections for VCC, DATA, and GND. With the grille facing you and the pins pointing down, the typical bare DHT22 pin order is VCC, DATA, NC, and GND. Leave NC open and place a 10 kΩ pull-up between DATA and 3.3 V if the sensor has no built-in pull-up. For a three-pin breakout, follow the board labels and check whether the resistor is already fitted.

![Bare DHT22 front view with a 10 kilo-ohm pull-up resistor joining VCC and DATA](docs/images/bare-dht22-pull-up.png)

Run the same publisher command with `--source dht22`, select **DHT22** on the dashboard, and set `WatchSource=dht22` when deploying to AWS.

</details>

[Raspberry Pi GPIO reference](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html#gpio) · [Adafruit DHT wiring guide](https://learn.adafruit.com/dht/connecting-to-a-dhtxx-sensor)

## Test the sensor on the Pi

Copy the telemetry source folder to `~/aviary-telemetry` on the Pi. From PowerShell, run the following from the extracted folder's parent and replace the SSH target with your own.

```powershell
scp -r .\aviary-telemetry YOUR_PI_USER@aviary.local:~/
```

Then run the following over SSH.

```bash
sudo apt update
sudo apt install -y python3-venv python3-lgpio

cd ~/aviary-telemetry
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install -r requirements.txt -r requirements-dht22.txt

.venv/bin/python publisher.py --source dht11 --gpio 4 --count 5 --interval 3
```

Both DHT models use the driver in `requirements-dht22.txt`. A good reading shows `"status": "ok"` with values in °C and percent relative humidity. The timestamp is Unix time in seconds.

```json
{
  "source": "dht11",
  "observed_at": 1796497020,
  "status": "ok",
  "temperature_c": 29.2,
  "humidity_pct": 36.0
}
```

![Terminal output from my DHT11 publisher test showing five successful JSON readings](docs/images/dht11-publisher-test.png)

*The Pi returned five successful readings in my first publisher check.*

<details>
<summary>The standalone DHT11 test I used during setup</summary>

```bash
.venv/bin/python - <<'PY'
import time
import board
import adafruit_dht

sensor = adafruit_dht.DHT11(board.D4, use_pulseio=False)
try:
    for attempt in range(5):
        try:
            print(f"{sensor.temperature:.1f} °C, {sensor.humidity:.1f}% humidity")
        except RuntimeError as error:
            print(f"Read {attempt + 1}: {error}")
        time.sleep(3)
finally:
    sensor.exit()
PY
```

![My standalone GPIO4 check printing five consecutive DHT11 readings](docs/images/dht11-local-test.webp)

</details>

If every attempt fails, check power, ground, and physical pin 7 before debugging AWS. Run one sensor reader at a time. I tested the DHT11 locally first, which let me check the wiring and driver before troubleshooting the network and cloud setup.

## Deploy to AWS

I deployed from Windows PowerShell with Python 3.12, AWS CLI v2, and the AWS SAM CLI. Run the workstation commands below from the telemetry source folder. Sign in with an AWS CLI profile that can deploy the stack and provision the IoT certificate. The example uses the profile `aviary` in `us-east-1`. AWS usage may incur charges.

[AWS CLI install guide](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) · [AWS SAM CLI install guide](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html)

```powershell
$env:AWS_PROFILE = 'aviary'
$env:AWS_DEFAULT_REGION = 'us-east-1'
$Stack = 'aviary-telemetry'
$WatchSource = 'dht11'

# If your profile uses browser-based AWS sign-in:
# aws login --profile $env:AWS_PROFILE --region $env:AWS_DEFAULT_REGION

# Make Python 3.12 discoverable by SAM during the build.
$Python312 = py -3.12 -c 'import sys; print(sys.executable)'
$env:Path = "$(Split-Path -Parent $Python312);$env:Path"

aws sts get-caller-identity
sam validate --lint
sam build

$Email = Read-Host 'Email address for alerts (optional)'
$Parameters = @("ParameterKey=WatchSource,ParameterValue=$WatchSource")
if ($Email) { $Parameters += "ParameterKey=AlertEmail,ParameterValue=$Email" }

sam deploy --stack-name $Stack --resolve-s3 --capabilities CAPABILITY_IAM `
  --confirm-changeset --parameter-overrides $Parameters
```

If you're starting without hardware, set `$WatchSource = 'simulated'` before deploying. The scheduled missing-telemetry check watches the configured source once its first sample lands. Confirm the SNS subscription email if you entered an address.

![CloudFormation deployment events for the Aviary IoT thing, DynamoDB table, and SNS topic](docs/images/aws-stack-deployment.png)

*CloudFormation creating the AWS resources during my SAM deployment.*

<details>
<summary>Provision the Pi's MQTT certificate</summary>

Run this in the same PowerShell session. The stack creates the IoT thing and policy. This step creates the device certificate and attaches both. If your device is already provisioned, reuse its existing certificate and key.

```powershell
$Pi = 'YOUR_PI_USER@aviary.local'
$Description = aws cloudformation describe-stacks --stack-name $Stack --output json
if ($LASTEXITCODE -ne 0) { throw 'Could not read the stack.' }
$Outputs = @{}
foreach ($Item in ($Description | ConvertFrom-Json).Stacks[0].Outputs) {
    $Outputs[$Item.OutputKey] = $Item.OutputValue
}

$Endpoint = aws iot describe-endpoint --endpoint-type iot:Data-ATS --query endpointAddress --output text
if ($LASTEXITCODE -ne 0) { throw 'Could not read the IoT endpoint.' }
$Device = $Outputs.DeviceId
$Table = $Outputs.TableName

if (Test-Path 'certs/device.key') { throw 'A device key already exists. Reuse it.' }
New-Item -ItemType Directory -Path certs -Force | Out-Null

$CertArn = aws iot create-keys-and-certificate --set-as-active `
  --certificate-pem-outfile certs/device.pem --private-key-outfile certs/device.key `
  --query certificateArn --output text
if ($LASTEXITCODE -ne 0) { throw 'Certificate creation failed.' }

aws iot attach-thing-principal --thing-name $Device --principal $CertArn --thing-principal-type EXCLUSIVE_THING
if ($LASTEXITCODE -ne 0) { throw 'Could not attach the certificate to the IoT thing.' }
aws iot attach-policy --policy-name $Outputs.DevicePolicy --target $CertArn
if ($LASTEXITCODE -ne 0) { throw 'Could not attach the IoT policy.' }
Invoke-WebRequest 'https://www.amazontrust.com/repository/AmazonRootCA1.pem' -OutFile certs/AmazonRootCA1.pem

ssh $Pi 'mkdir -p ~/aviary-telemetry/certs && chmod 700 ~/aviary-telemetry/certs'
scp certs/device.pem certs/device.key certs/AmazonRootCA1.pem "${Pi}:~/aviary-telemetry/certs/"
ssh $Pi 'chmod 600 ~/aviary-telemetry/certs/device.key'
Write-Output "Endpoint: $Endpoint"
Write-Output "Device: $Device"
```

Keep `certs/` and `publisher.env` out of Git. The Pi uses its IoT client certificate. The workstation uses its AWS profile for deployment and dashboard access.

</details>

### Send a few readings and open the live dashboard

On the Pi, replace the endpoint and the device ID with your stack values. The default device ID is `aviary-environment`.

```bash
cd ~/aviary-telemetry
ENDPOINT='YOUR_AWS_IOT_DATA_ENDPOINT'
DEVICE='aviary-environment'

.venv/bin/python publisher.py --source dht11 --gpio 4 --count 5 --interval 10 \
  --endpoint "$ENDPOINT" --device-id "$DEVICE" --ca certs/AmazonRootCA1.pem \
  --cert certs/device.pem --key certs/device.key
```

The simulator only needs the MQTT dependency in `requirements.txt`. For an AWS test with simulated failures and threshold breaches, replace `--source dht11 --gpio 4 --count 5` with `--source simulated --scenario demo --count 16`. A `Published` log confirms the MQTT acknowledgement. To confirm the full path, look for new items in the DynamoDB table or open the AWS-backed dashboard.

![PowerShell showing five DHT11 readings retrieved from DynamoDB, with humidity, temperature, and timestamp columns](docs/images/dynamodb-first-readings.png)

*I queried DynamoDB and found the temperature and humidity readings the Pi had just sent.*

Back in PowerShell, use a profile with DynamoDB `Query` and `GetItem` permissions on the telemetry table. The dashboard uses Boto3. The install command includes the CRT dependency for profiles authenticated through `aws login`.

```powershell
$Table = aws cloudformation describe-stacks --stack-name $Stack `
  --query 'Stacks[0].Outputs[?OutputKey==`TableName`].OutputValue | [0]' --output text

py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dashboard.txt 'boto3[crt]'
.\.venv\Scripts\python.exe dashboard_server.py --table $Table --region $env:AWS_DEFAULT_REGION --profile $env:AWS_PROFILE
```

Open [127.0.0.1:8787](http://127.0.0.1:8787/) and select **DHT11**. Check that the latest reading matches what the Pi published. You can switch between the last 1, 6, or 24 hours and select the [data source](docs/images/dashboard-source-selector.png).

![Aviary's one-hour dashboard view showing a DHT11 reading of 29.2 °C and 36% relative humidity from DynamoDB](docs/images/dashboard-live-readings.webp)

## Start the publisher at boot

Once the manual test works, create `~/aviary-telemetry/publisher.env` on the Pi:

```dotenv
TELEMETRY_SOURCE=dht11
IOT_ENDPOINT=YOUR_AWS_IOT_DATA_ENDPOINT
IOT_DEVICE=aviary-environment
```

Stop the manual publisher before enabling the service. Both use the same MQTT client ID. The service expects `.venv` and the certificate files under `~/aviary-telemetry`.

```bash
cd ~/aviary-telemetry
mkdir -p ~/.config/systemd/user
cp aviary-telemetry.service ~/.config/systemd/user/
systemctl --user daemon-reload
sudo loginctl enable-linger "$USER"
systemctl --user enable --now aviary-telemetry.service
journalctl --user -u aviary-telemetry.service -f
```

## Alerts and troubleshooting

| Alert | Default trigger |
| --- | --- |
| Temperature out of range | Below 5 °C or above 35 °C |
| Humidity out of range | Below 25% or above 80% |
| Sensor read failure | Three consecutive `read_error` events |
| Missing telemetry | Five minutes without an accepted event from the watched source |

I tested the missing-telemetry alert by stopping the publisher. Once the Pi started sending again, the alert history showed the condition as cleared. An explicit `read_error` means the Pi is online and the sensor read failed. A missing-telemetry alert means AWS stopped receiving accepted events. Those two cases give me different places to look first.

![Amazon SNS email titled Aviary (dht11): telemetry missing opened](docs/images/sns-missing-telemetry-email.png)

*The SNS email I received after the reporting gap.*

- **The Pi reads the sensor, but the dashboard is blank.** Check the dashboard source and AWS Region, then check the publisher for an MQTT acknowledgement. If it published successfully, look at the ingestion Lambda logs in CloudWatch.
- **Lambda fails when opening or clearing an alert.** I hit this on an early build. DynamoDB returned the stored state version as a `Decimal`, and the alert key formats it as an integer. The fix in `backend/telemetry.py` is `version = int(previous.get("version", 0))`. Rebuild and redeploy if you're running the earlier package.
- **I want to test the SNS email.** Confirm the subscription and then trigger an alert on the watched source. With the one-minute watchdog schedule, the five-minute missing-telemetry alert usually takes about five to six minutes to appear after the last accepted sample.

Thresholds are set in [`template.yaml`](template.yaml). Readings and alert records are eligible for DynamoDB expiration after 30 days.

## AWS cost expectations

At one reading per minute, a single Pi sends **43,200 readings in 30 days**. This estimate uses public on-demand prices in `us-east-1` before credits or free allowances.

| Usage over 30 days | Estimated cost |
| --- | ---: |
| IoT Core messaging, connectivity, and one rule with one action per reading | **$0.06** |
| DynamoDB writes for the reading and state items in each transaction | **$0.11** |

The DynamoDB estimate assumes two items of up to 1 KB per reading. Table reads, extra alert writes, storage, Lambda, CloudWatch, SNS, and the SAM deployment bucket are separate. Lambda's standard DynamoDB Streams trigger can poll the stream without a separate Streams read charge.

When the Pi is off, it stops publishing readings. The EventBridge rule still invokes Lambda every minute until I pause it. I pause the rule during planned downtime to avoid missing-telemetry emails. The CloudWatch alarm, retained logs, table storage, and deployment artifacts can still incur charges. For the actual amount, check **AWS Billing and Cost Management → Bills**.

[AWS IoT Core pricing](https://aws.amazon.com/iot-core/pricing/) · [DynamoDB pricing](https://aws.amazon.com/dynamodb/pricing/) · [CloudWatch pricing](https://aws.amazon.com/cloudwatch/pricing/)

### Pause and restore email alerts during planned downtime

Run these commands in Windows PowerShell using the AWS profile and Region you deployed with. Aviary has two paths for downtime-related email. EventBridge runs the missing-telemetry check, and CloudWatch sends a separate email when either Lambda reports an error.

**Find the watchdog rule.** Run this in each new PowerShell session before pausing or restoring alerts.

```powershell
$awsArgs = @('--profile', 'aviary', '--region', 'us-east-1')
$stack = 'aviary-telemetry'
$alarm = "${stack}-pipeline-errors"

$rule = aws cloudformation list-stack-resources --stack-name $stack @awsArgs `
  --query "StackResourceSummaries[?ResourceType=='AWS::Events::Rule' && contains(LogicalResourceId, 'StaleWatch')].PhysicalResourceId | [0]" `
  --output text

if ($LASTEXITCODE -ne 0 -or -not $rule -or $rule -eq 'None') {
    throw 'Could not find the Aviary watchdog rule.'
}
```

**Pause before powering down the Pi.** CloudWatch continues to evaluate the alarm with its email action muted. The SNS subscription stays in place, so incoming readings can still trigger sensor alerts while the publisher is running.

```powershell
aws cloudwatch disable-alarm-actions --alarm-names $alarm @awsArgs
if ($LASTEXITCODE -ne 0) { throw 'Could not mute the pipeline alarm.' }

aws events disable-rule --name $rule @awsArgs
if ($LASTEXITCODE -ne 0) { throw 'Could not pause the watchdog.' }
```

**Restore after boot.** Wait until a fresh reading appears in the dashboard, then turn both back on.

```powershell
aws events enable-rule --name $rule @awsArgs
if ($LASTEXITCODE -ne 0) { throw 'Could not resume the watchdog.' }

aws cloudwatch enable-alarm-actions --alarm-names $alarm @awsArgs
if ($LASTEXITCODE -ne 0) { throw 'Could not restore the pipeline alarm actions.' }
```

**Check the state after either change.** The commands below should show `False` and `DISABLED` when paused, or `True` and `ENABLED` when restored.

```powershell
aws cloudwatch describe-alarms --alarm-names $alarm @awsArgs --query 'MetricAlarms[0].ActionsEnabled' --output text
aws events describe-rule --name $rule @awsArgs --query 'State' --output text
```

## Where the code lives

| File | What it does |
| --- | --- |
| [`publisher.py`](publisher.py) | Reads the DHT sensor or simulator and sends JSON over MQTT. |
| [`backend/telemetry.py`](backend/telemetry.py) | Validates readings and decides when alerts open or clear. |
| [`backend/cloud.py`](backend/cloud.py) | Writes readings and alert state to DynamoDB and sends notifications via SNS. |
| [`template.yaml`](template.yaml) | Defines the AWS resources and alert defaults. |
| [`dashboard_server.py`](dashboard_server.py) and [`dashboard/`](dashboard/) | Serve the dashboard and query DynamoDB or replay the local demo. |
| [`aviary-telemetry.service`](aviary-telemetry.service) | Runs the publisher on the Pi at boot and restarts it on failure. |
