import csv
import json
import os
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
import pandas as pd

import paho.mqtt.client as mqtt
import joblib

MODEL_PATH = Path(__file__).resolve().parent / "buzzer_kmeans_model.joblib"
MQTT_BROKER = "broker.hivemq.com"
MQTT_PORT = 1883

TOPIC_PUB = "sic8/katasakirayoaja/studycase/studytracker/pub"
TOPIC_CMD = "sic8/katasakirayoaja/studycase/studytracker/cmd"

CSV_FILE = "data.csv"
LOG_INTERVAL_SEC = 3.0
DISTANCE_LIMIT_CM = 70.0
DARK_LIGHT_LIMIT = 50.0
WIB = ZoneInfo("Asia/Jakarta")

CSV_HEADERS = [
    "jarak",
    "Intensitas_cahaya",
    "isBuzzing",
    "LEDisON",
    "Date",
    "Time",
]

CLUSTER_ACTION_MAP = {
    0: {"buzzer": False, "brightness": 200},
    1: {"buzzer": True, "brightness": 80},
}

pipeline = None
feature_cols = ["jarak", "Intensitas_cahaya"]
profiles = None

try:
    bundle = joblib.load(MODEL_PATH)
    if isinstance(bundle, dict):
        pipeline = bundle.get("pipeline")
        feature_cols = list(bundle.get("features", feature_cols))
        profiles = bundle.get("profiles")
    else:
        pipeline = bundle

    if pipeline is None or not hasattr(pipeline, "predict"):
        raise ValueError("Loaded artifact does not contain a valid estimator with .predict()")
except Exception as exc:
    print(f"[WARN] Could not load model ({MODEL_PATH}): {exc}")
    pipeline = None

state_lock = threading.Lock()
latest_telemetry = None

CLUSTER_ACTION_MAP = {
    0: {"buzzer": False, "brightness": 200},
    1: {"buzzer": True, "brightness": 80},
}

def compute_fallback_command(jarak: float, cahaya: float, penalty_time: int) -> dict:
    buzzer = bool(jarak > DISTANCE_LIMIT_CM and penalty_time > 10)
    if cahaya < DARK_LIGHT_LIMIT:
        brightness = int(max(0, min(255, round((DARK_LIGHT_LIMIT - cahaya) * 4.5))))
    else:
        brightness = 0
    return {"buzzer": buzzer, "brightness": brightness}

def determine_actuator_payload(jarak: float, intensitas_cahaya: float, penalty_time: int = 0) -> dict:
    if pipeline is None:
        fallback = compute_fallback_command(jarak, intensitas_cahaya, penalty_time)
        return {**fallback, "cluster": None, "source": "fallback"}

    # Build feature row dynamically using the exact feature names saved during training
    row_data = {
        "jarak": jarak,
        "Intensitas_cahaya": intensitas_cahaya,
        "cahaya": intensitas_cahaya,
        "penalty_time": penalty_time,
    }
    input_df = pd.DataFrame([{col: row_data.get(col, 0.0) for col in feature_cols}])

    cluster_id = int(pipeline.predict(input_df)[0])
    action = CLUSTER_ACTION_MAP.get(cluster_id)

    if action is None:
        fallback = compute_fallback_command(jarak, intensitas_cahaya, penalty_time)
        return {**fallback, "cluster": cluster_id, "source": "fallback_unmapped_cluster"}

    return {
        "buzzer": bool(action["buzzer"]),
        "brightness": int(max(0, min(255, action["brightness"]))),
        "cluster": cluster_id,
        "source": "kmeans",
    }

def ensure_csv_exists(filepath: str):
    if not os.path.exists(filepath) or os.path.getsize(filepath) == 0:
        with open(filepath, mode="w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(CSV_HEADERS)
        return

    with open(filepath, mode="r", newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        first_row = next(reader, None)

    if first_row != CSV_HEADERS:
        backup_path = f"{filepath}.{int(time.time())}.bak"
        os.replace(filepath, backup_path)
        print(f"[WARN] Header mismatch; backed up old CSV to '{backup_path}' and created fresh '{filepath}'.")
        with open(filepath, mode="w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(CSV_HEADERS)


def compute_command(jarak: float, cahaya: float, penalty_time: int) -> dict:
    buzzer = bool(jarak > DISTANCE_LIMIT_CM and penalty_time > 10)
    if cahaya < DARK_LIGHT_LIMIT:
        brightness = int(max(0, min(255, round((DARK_LIGHT_LIMIT - cahaya) * 4.5))))
    else:
        brightness = 0
    return {
        "buzzer": buzzer,
        "brightness": brightness,
    }


def append_csv_row(filepath: str, row_dict: dict):
    ensure_csv_exists(filepath)
    with open(filepath, mode="a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([row_dict.get(col, "") for col in CSV_HEADERS])


def on_connect(client, userdata, flags, reason_code, properties=None):
    if reason_code == 0:
        print(f"Connected to {MQTT_BROKER}:{MQTT_PORT}")
        client.subscribe(TOPIC_PUB)
        print(f"Subscribed to {TOPIC_PUB}")
    else:
        print(f"MQTT connect failed: {reason_code}")


def on_message(client, userdata, msg):
    global latest_telemetry
    try:
        raw = msg.payload.decode("utf-8").strip()
        payload = json.loads(raw)

        record = {
            "cahaya": float(payload.get("cahaya", 0)),
            "jarak": float(payload.get("jarak", 0)),
            "penalty_time": int(payload.get("penalty_time", 0)),
        }

        with state_lock:
            latest_telemetry = record

    except Exception as exc:
        print(f"[ERROR] Failed to parse MQTT payload: {exc}")


def main():
    ensure_csv_exists(CSV_FILE)

    client = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id=f"studytracker_logger_{int(time.time())}",
    )
    client.on_connect = on_connect
    client.on_message = on_message
    client.reconnect_delay_set(min_delay=1, max_delay=15)

    client.connect(MQTT_BROKER, MQTT_PORT, keepalive=60)
    client.loop_start()

    print(f"Logging every {LOG_INTERVAL_SEC}s to '{CSV_FILE}' and publishing commands to '{TOPIC_CMD}'...")

    try:
        while True:
            time.sleep(LOG_INTERVAL_SEC)

            with state_lock:
                snap = dict(latest_telemetry) if latest_telemetry is not None else None

            if snap is None:
                print("[WAIT] No telemetry received yet...")
                continue

            decision = determine_actuator_payload(
                jarak=snap["jarak"],
                intensitas_cahaya=snap["cahaya"],
                penalty_time=snap["penalty_time"],
            )
            cmd_payload = {
                "buzzer": decision["buzzer"],
                "brightness": decision["brightness"],
            }
            client.publish(TOPIC_CMD, json.dumps(cmd_payload), qos=0)

            now = datetime.now(WIB)
            is_buzzing = 1 if cmd_payload["buzzer"] else 0
            led_is_on = 1 if cmd_payload["brightness"] > 0 else 0

            row = {
                "jarak": snap["jarak"],
                "Intensitas_cahaya": snap["cahaya"],
                "isBuzzing": is_buzzing,
                "LEDisON": led_is_on,
                "Date": now.strftime("%Y-%m-%d"),
                "Time": now.strftime("%H:%M:%S"),
            }
            append_csv_row(CSV_FILE, row)

            print(
                f"[{row['Date']} {row['Time']}] "
                f"jarak={row['jarak']:.1f}cm, Intensitas_cahaya={row['Intensitas_cahaya']:.1f}%, "
                f"isBuzzing={is_buzzing}, LEDisON={led_is_on} | CMD={json.dumps(cmd_payload)}"
            )

    except KeyboardInterrupt:
        print("\nStopping logger...")
    finally:
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()