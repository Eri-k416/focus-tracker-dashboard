import csv
import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import joblib
import pandas as pd
import paho.mqtt.client as mqtt

from model import train_and_save_model

BASE_DIR = Path(__file__).resolve().parent
MODEL_PATH = BASE_DIR / "buzzer_kmeans_model.joblib"
CSV_FILE = BASE_DIR / "data.csv"

MQTT_BROKER = "broker.hivemq.com"
MQTT_PORT = 1883

TOPIC_PUB = "sic8/katasakirayoaja/studycase/studytracker/pub"
TOPIC_CMD = "sic8/katasakirayoaja/studycase/studytracker/cmd"

LOG_INTERVAL_SEC = 2.0
WIB = ZoneInfo("Asia/Jakarta")

CSV_HEADERS = [
    "jarak",
    "Intensitas_cahaya",
    "isBuzzing",
    "LEDisON",
    "cluster",
    "status",
    "Date",
    "Time",
]

DEFAULT_PROFILES = {
    0: {
        "status": "Cluster 0",
        "r": 255,
        "g": 255,
        "b": 255,
        "brightness": 255,
        "adaptive_white": True,
        "buzzer_on": True,
        "buzzer_mode": "alarm",
    },
    1: {
        "status": "Cluster 1",
        "r": 0,
        "g": 0,
        "b": 0,
        "brightness": 0,
        "adaptive_white": False,
        "buzzer_on": False,
        "buzzer_mode": "off",
    },
    2: {
        "status": "Cluster 2",
        "r": 255,
        "g": 255,
        "b": 255,
        "brightness": 255,
        "adaptive_white": True,
        "buzzer_on": False,
        "buzzer_mode": "off",
    },
    3: {
        "status": "Cluster 3",
        "r": 0,
        "g": 0,
        "b": 0,
        "brightness": 0,
        "adaptive_white": False,
        "buzzer_on": True,
        "buzzer_mode": "alarm",
    },
}

pipeline = None
feature_cols = ["jarak", "Intensitas_cahaya"]
cluster_profiles = dict(DEFAULT_PROFILES)


def load_clustering_model():
    global pipeline, feature_cols, cluster_profiles
    try:
        bundle = joblib.load(MODEL_PATH)
        if isinstance(bundle, dict):
            pipeline = bundle.get("pipeline")
            feature_cols = list(bundle.get("features", feature_cols))
            loaded_profiles = bundle.get("profiles")
            if isinstance(loaded_profiles, dict) and loaded_profiles:
                cluster_profiles = {int(k): v for k, v in loaded_profiles.items()}
        else:
            pipeline = bundle

        if pipeline is None or not hasattr(pipeline, "predict"):
            raise ValueError("Model tidak memiliki method .predict()")

        print(f"[MODEL] Loaded K-Means bundle from '{MODEL_PATH}' | features={feature_cols}")
        for cid in sorted(cluster_profiles):
            prof = cluster_profiles[cid]
            print(
                f"        Cluster {cid} -> {prof.get('status', prof.get('class_name'))} "
                f"(buzzer_mode={prof.get('buzzer_mode', 'off')}, "
                f"adaptive_white={prof.get('adaptive_white', False)})"
            )
    except Exception as exc:
        print(f"[WARN] Gagal memuat model '{MODEL_PATH}': {exc}")
        print("[WARN] Jalankan 'python model.py' terlebih dahulu untuk membuat model K-Means.")
        pipeline = None


def compute_adaptive_white_pwm(cahaya_persen: float) -> int:
    """
    Pada telemetri live ESP32, cahaya_persen mendekati 0 berarti semakin GELAP/REDUP.
    Petakan nilai gelap (0..35%) ke kecerahan PWM LED putih (255..80).
    """
    clamped = max(0.0, min(35.0, float(cahaya_persen)))
    pwm = round(255.0 - (clamped / 35.0) * 175.0)
    return int(max(80, min(255, pwm)))


def determine_actuator_payload(jarak_cm: float, cahaya_persen: float) -> dict:
    jarak_val = max(0.0, min(400.0, float(jarak_cm)))
    # Batasi input fitur jarak ke rentang training data2.csv (<=130 cm) agar nilai
    # timeout ultrasonik 400 cm di ruangan terang tetap masuk Cluster 3 (bukan Cluster 0).
    jarak_for_model = min(130.0, jarak_val)
    cahaya_val = max(0.0, min(100.0, float(cahaya_persen)))

    with model_lock:
        active_pipe = pipeline
        active_cols = list(feature_cols)
        active_profiles = dict(cluster_profiles)

    if active_pipe is None:
        return {
            "cluster": -1,
            "status": "Model_Belum_Dimuat",
            "r": 0,
            "g": 0,
            "b": 0,
            "brightness": 0,
            "buzzer": False,
            "buzzer_mode": "off",
            "source": "error_no_model",
        }

    row_data = {
        "jarak_cm": jarak_for_model,
        "jarak": jarak_for_model,
        "cahaya_persen": cahaya_val,
        "Intensitas_cahaya": cahaya_val,
        "cahaya": cahaya_val,
    }
    input_df = pd.DataFrame([{col: row_data.get(col, 0.0) for col in active_cols}])
    cluster_id = int(active_pipe.predict(input_df)[0])
    profile = active_profiles.get(cluster_id, DEFAULT_PROFILES.get(cluster_id))

    if profile is None:
        return {
            "cluster": cluster_id,
            "status": f"Cluster_{cluster_id}",
            "r": 0,
            "g": 0,
            "b": 0,
            "brightness": 0,
            "buzzer": False,
            "buzzer_mode": "off",
            "source": "kmeans_unmapped",
        }

    if profile.get("adaptive_white", False):
        white_pwm = compute_adaptive_white_pwm(cahaya_val)
        r_val, g_val, b_val = white_pwm, white_pwm, white_pwm
        brightness = white_pwm
    else:
        r_val = int(max(0, min(255, profile.get("r", 0))))
        g_val = int(max(0, min(255, profile.get("g", 0))))
        b_val = int(max(0, min(255, profile.get("b", 0))))
        brightness = max(r_val, g_val, b_val)

    buzzer_mode = str(profile.get("buzzer_mode", "off"))
    buzzer_active = bool(profile.get("buzzer_on", buzzer_mode == "alarm"))

    return {
        "cluster": cluster_id,
        "status": str(profile.get("status", profile.get("class_name", f"Cluster_{cluster_id}"))),
        "r": r_val,
        "g": g_val,
        "b": b_val,
        "brightness": int(brightness),
        "buzzer": buzzer_active,
        "buzzer_mode": buzzer_mode,
        "source": "kmeans",
    }


def ensure_csv_exists(filepath: Path):
    if not filepath.exists() or filepath.stat().st_size == 0:
        with open(filepath, mode="w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(CSV_HEADERS)
        return

    with open(filepath, mode="r", newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        first_row = next(reader, None)

    if first_row != CSV_HEADERS:
        backup_path = filepath.with_name(f"{filepath.name}.{int(time.time())}.bak")
        os.replace(filepath, backup_path)
        print(f"[INFO] Header CSV lama di-backup ke '{backup_path.name}'; membuat '{filepath.name}' baru.")
        with open(filepath, mode="w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(CSV_HEADERS)


def append_csv_row(filepath: Path, row_dict: dict):
    ensure_csv_exists(filepath)
    with open(filepath, mode="a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([row_dict.get(col, "") for col in CSV_HEADERS])


model_lock = threading.Lock()
state_lock = threading.Lock()
csv_lock = threading.Lock()
latest_snapshot = None
last_logged_time = 0.0
last_logged_cluster = None
last_logged_jarak = None
last_logged_cahaya = None
new_rows_since_retrain = 0

CHANGE_JARAK_THRESHOLD_CM = 2.0
CHANGE_CAHAYA_THRESHOLD_PCT = 2.0
MIN_CHANGE_LOG_GAP_SEC = 0.5
# Model belajar ulang dari data2.csv + seluruh data.csv setiap interval ini
RETRAIN_INTERVAL_SEC = 120


retrain_running = threading.Event()


def retrain_kmeans_online():
    global pipeline, feature_cols, cluster_profiles
    try:
        bundle = train_and_save_model(
            include_live=True, verbose=False, next_retrain_sec=RETRAIN_INTERVAL_SEC
        )
        with model_lock:
            pipeline = bundle["pipeline"]
            feature_cols = list(bundle["features"])
            cluster_profiles = {int(k): v for k, v in bundle["profiles"].items()}
        print(
            f"[RE-LEARN] Model v{bundle['version']} selesai belajar "
            f"(data_lama={bundle['n_base_rows']} + data_baru={bundle['n_live_rows']} baris, "
            f"silhouette={bundle['metrics']['silhouette']:.4f}, "
            f"pindah cluster={bundle['n_reassigned']}). "
            f"Berikutnya dalam {RETRAIN_INTERVAL_SEC // 60} menit."
        )
    except Exception as exc:
        print(f"[WARN] Gagal re-train K-Means otomatis: {exc}")
    finally:
        retrain_running.clear()


def trigger_retrain_background():
    # Re-learning jalan di thread terpisah agar perintah aktuator ke ESP32 tidak tertunda
    if retrain_running.is_set():
        return
    retrain_running.set()
    threading.Thread(target=retrain_kmeans_online, daemon=True).start()


def write_snapshot_to_csv(snap: dict, reason: str = "periodic"):
    now = datetime.now(WIB)
    cmd_payload = snap["cmd"]
    decision = snap["decision"]
    is_buzzing = 1 if cmd_payload["buzzer"] else 0
    led_is_on = 1 if cmd_payload["brightness"] > 0 else 0

    row = {
        "jarak": round(snap["jarak"], 1),
        "Intensitas_cahaya": round(snap["cahaya"], 1),
        "isBuzzing": is_buzzing,
        "LEDisON": led_is_on,
        "cluster": decision["cluster"],
        "status": decision["status"],
        "Date": now.strftime("%Y-%m-%d"),
        "Time": now.strftime("%H:%M:%S"),
    }
    with csv_lock:
        append_csv_row(CSV_FILE, row)

    print(
        f"[{row['Date']} {row['Time']}] ({reason}) "
        f"jarak={row['jarak']:.1f}cm, cahaya={row['Intensitas_cahaya']:.0f}% -> "
        f"C{row['cluster']} ({row['status']}) | "
        f"RGB=({cmd_payload['r']},{cmd_payload['g']},{cmd_payload['b']}) "
        f"buzzer={cmd_payload['buzzer_mode']}"
    )


def build_cmd_json(decision: dict) -> dict:
    return {
        "cluster": decision["cluster"],
        "status": decision["status"],
        "r": decision["r"],
        "g": decision["g"],
        "b": decision["b"],
        "brightness": decision["brightness"],
        "buzzer": decision["buzzer"],
        "buzzer_mode": decision["buzzer_mode"],
    }


def on_connect(client, userdata, flags, reason_code, properties=None):
    if reason_code == 0:
        print(f"[MQTT] Connected to {MQTT_BROKER}:{MQTT_PORT}")
        client.subscribe(TOPIC_PUB)
        print(f"[MQTT] Subscribed to telemetry : {TOPIC_PUB}")
        print(f"[MQTT] Publishing commands to  : {TOPIC_CMD}")
    else:
        print(f"[MQTT] Connect failed: reason_code={reason_code}")


def on_message(client, userdata, msg):
    global latest_snapshot, last_logged_time, last_logged_cluster, last_logged_jarak, last_logged_cahaya
    try:
        raw = msg.payload.decode("utf-8").strip()
        payload = json.loads(raw)

        jarak_val = float(payload.get("jarak_cm", payload.get("jarak", 0.0)))
        cahaya_val = float(payload.get("cahaya_persen", payload.get("cahaya", 0.0)))

        # 1. Jalur Aktuator: prediksi K-Means & kirim balik ke ESP32 secara REAL-TIME
        decision = determine_actuator_payload(jarak_val, cahaya_val)
        cmd_payload = build_cmd_json(decision)
        client.publish(TOPIC_CMD, json.dumps(cmd_payload), qos=0)

        # 2. Jalur Logging Perubahan: langsung catat ke CSV jika ada perubahan sensor/cluster
        now_ts = time.monotonic()
        snap_to_log = None
        with state_lock:
            latest_snapshot = {
                "jarak": jarak_val,
                "cahaya": cahaya_val,
                "decision": decision,
                "cmd": cmd_payload,
            }
            cluster_changed = (decision["cluster"] != last_logged_cluster)
            jarak_changed = (
                last_logged_jarak is None
                or abs(jarak_val - last_logged_jarak) >= CHANGE_JARAK_THRESHOLD_CM
            )
            cahaya_changed = (
                last_logged_cahaya is None
                or abs(cahaya_val - last_logged_cahaya) >= CHANGE_CAHAYA_THRESHOLD_PCT
            )
            has_change = cluster_changed or jarak_changed or cahaya_changed

            if has_change and (now_ts - last_logged_time >= MIN_CHANGE_LOG_GAP_SEC):
                last_logged_time = now_ts
                last_logged_cluster = decision["cluster"]
                last_logged_jarak = jarak_val
                last_logged_cahaya = cahaya_val
                snap_to_log = dict(latest_snapshot)

        if snap_to_log is not None:
            write_snapshot_to_csv(snap_to_log, reason="change")

    except Exception as exc:
        print(f"[ERROR] Gagal memproses payload MQTT: {exc}")


def create_mqtt_client() -> mqtt.Client:
    client_id = f"studytracker_aiot_backend_{int(time.time())}"
    if hasattr(mqtt, "CallbackAPIVersion"):
        client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=client_id,
        )
    else:
        client = mqtt.Client(client_id=client_id)
    client.on_connect = on_connect
    client.on_message = on_message
    client.reconnect_delay_set(min_delay=1, max_delay=15)
    return client


def main():
    global last_logged_time, last_logged_cluster, last_logged_jarak, last_logged_cahaya
    load_clustering_model()
    ensure_csv_exists(CSV_FILE)

    client = create_mqtt_client()
    client.connect(MQTT_BROKER, MQTT_PORT, keepalive=60)
    client.loop_start()

    print(
        f"[READY] Closed-loop AIoT backend aktif. "
        f"Grafik CSV konstan setiap {LOG_INTERVAL_SEC}s (+ instan saat berubah) -> '{CSV_FILE.name}'"
    )

    # Belajar sekali saat start agar countdown di dashboard langsung jalan
    retrain_running.set()
    retrain_kmeans_online()
    last_retrain_ts = time.monotonic()

    last_wait_notice = 0.0
    try:
        while True:
            time.sleep(0.2)
            now_ts = time.monotonic()
            snap_to_log = None

            if now_ts - last_retrain_ts >= RETRAIN_INTERVAL_SEC:
                last_retrain_ts = now_ts
                trigger_retrain_background()

            with state_lock:
                has_data = latest_snapshot is not None
                if has_data and (now_ts - last_logged_time >= LOG_INTERVAL_SEC):
                    last_logged_time = now_ts
                    last_logged_cluster = latest_snapshot["decision"]["cluster"]
                    last_logged_jarak = latest_snapshot["jarak"]
                    last_logged_cahaya = latest_snapshot["cahaya"]
                    snap_to_log = dict(latest_snapshot)

            if snap_to_log is not None:
                write_snapshot_to_csv(snap_to_log, reason="2s-tick")
            elif not has_data and (now_ts - last_wait_notice >= 5.0):
                last_wait_notice = now_ts
                print("[WAIT] Menunggu telemetri sensor dari ESP32...")
    except KeyboardInterrupt:
        print("\n[STOP] Menghentikan backend...")
    finally:
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
