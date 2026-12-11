import csv
import os
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import joblib
import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import (
    calinski_harabasz_score,
    davies_bouldin_score,
    silhouette_score,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

BASE_DIR = Path(__file__).resolve().parent
DATASET_PATH = BASE_DIR / "data2.csv"
LIVE_CSV_PATH = BASE_DIR / "data.csv"
MODEL_OUTPUT_PATH = BASE_DIR / "buzzer_kmeans_model.joblib"
HISTORY_PATH = BASE_DIR / "model_history.csv"
FEATURES = ["jarak", "Intensitas_cahaya"]
N_CLUSTERS = 4
WIB = ZoneInfo("Asia/Jakarta")

HISTORY_HEADERS = (
    ["version", "trained_at", "next_retrain_at", "n_base", "n_live", "n_total",
     "silhouette", "davies_bouldin", "calinski_harabasz", "n_reassigned"]
    + [f"c{i}_{k}" for i in range(N_CLUSTERS) for k in ("jarak", "cahaya", "count")]
)

# Titik awal centroid (jarak cm, cahaya %) agar urutan ID Cluster 0..3 selalu konsisten
# setiap kali model belajar ulang (re-fit) dengan tambahan data baru.
ANCHOR_CENTERS_ORIG = np.array(
    [
        [126.5, 15.7],  # Cluster 0: Kejauhan + Gelap
        [23.0, 50.3],   # Cluster 1: Di Meja + Terang
        [29.9, 18.7],   # Cluster 2: Di Meja + Gelap
        [112.2, 51.4],  # Cluster 3: Kejauhan + Terang
    ],
    dtype=float,
)


def convert_raw_ldr_to_esp32_percent(series: pd.Series) -> pd.Series:
    """
    data2.csv menyimpan Intensitas_cahaya pada skala 0-1023 (nilai kecil = gelap).
    Konversi linear ke 0-100% menyamakan skala dengan telemetri live ESP32.
    """
    return ((pd.to_numeric(series, errors="coerce") / 1023.0) * 100.0).clip(0.0, 100.0)


def load_base_dataset(filepath: Path = DATASET_PATH) -> pd.DataFrame:
    df_raw = pd.read_csv(filepath)
    df = pd.DataFrame(
        {
            "jarak": pd.to_numeric(df_raw["jarak"], errors="coerce"),
            "Intensitas_cahaya": convert_raw_ldr_to_esp32_percent(df_raw["Intensitas_cahaya"]),
        }
    ).dropna()
    df["source"] = "data_lama"
    return df.reset_index(drop=True)


def load_live_dataset(filepath: Path = LIVE_CSV_PATH) -> pd.DataFrame:
    if not filepath.exists() or filepath.stat().st_size == 0:
        return pd.DataFrame(columns=["jarak", "Intensitas_cahaya", "source"])
    try:
        df_live = pd.read_csv(filepath)
    except Exception:
        return pd.DataFrame(columns=["jarak", "Intensitas_cahaya", "source"])

    if "jarak" not in df_live.columns or "Intensitas_cahaya" not in df_live.columns:
        return pd.DataFrame(columns=["jarak", "Intensitas_cahaya", "source"])

    df = pd.DataFrame(
        {
            # Batasi outlier timeout 400 cm ke 130 cm saat fitting agar centroid tidak bergeser ekstrem
            "jarak": pd.to_numeric(df_live["jarak"], errors="coerce").clip(2.0, 130.0),
            "Intensitas_cahaya": pd.to_numeric(df_live["Intensitas_cahaya"], errors="coerce").clip(0.0, 100.0),
            # Label cluster saat data dicatat (prediksi model versi sebelumnya)
            "old_cluster": pd.to_numeric(df_live.get("cluster"), errors="coerce") if "cluster" in df_live.columns else float("nan"),
        }
    ).dropna(subset=FEATURES)
    df["source"] = "data_baru"
    return df.reset_index(drop=True)


def next_model_version() -> int:
    if not HISTORY_PATH.exists() or HISTORY_PATH.stat().st_size == 0:
        return 1
    try:
        hist = pd.read_csv(HISTORY_PATH)
        return int(hist["version"].max()) + 1 if not hist.empty else 1
    except Exception:
        return 1


def append_history_row(row: dict):
    new_file = not HISTORY_PATH.exists() or HISTORY_PATH.stat().st_size == 0
    with open(HISTORY_PATH, mode="a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if new_file:
            writer.writerow(HISTORY_HEADERS)
        writer.writerow([row.get(col, "") for col in HISTORY_HEADERS])


def build_cluster_profiles(df_clustered: pd.DataFrame) -> dict:
    means = df_clustered.groupby("cluster")[FEATURES].mean()
    jarak_mid = float(means["jarak"].median())
    cahaya_mid = float(means["Intensitas_cahaya"].median())

    profiles = {}
    for cid in sorted(means.index):
        cid_int = int(cid)
        mean_j = float(means.loc[cid, "jarak"])
        mean_c = float(means.loc[cid, "Intensitas_cahaya"])
        is_far = mean_j >= jarak_mid
        is_dark = mean_c < cahaya_mid

        if is_far:
            kondisi = "Meninggalkan Meja / Kejauhan (Gelap)" if is_dark else "Meninggalkan Meja / Kejauhan (Terang)"
            profiles[cid_int] = {
                "status": f"Cluster {cid_int}",
                "class_name": f"Cluster {cid_int}",
                "description": f"{kondisi} | mean jarak={mean_j:.1f} cm, cahaya={mean_c:.1f}%",
                "r": 255 if is_dark else 0,
                "g": 255 if is_dark else 0,
                "b": 255 if is_dark else 0,
                "brightness": 255 if is_dark else 0,
                "adaptive_white": bool(is_dark),
                "buzzer_on": True,
                "buzzer_mode": "alarm",
            }
        elif is_dark:
            profiles[cid_int] = {
                "status": f"Cluster {cid_int}",
                "class_name": f"Cluster {cid_int}",
                "description": f"Di Meja - Kurang Cahaya (Gelap) | mean jarak={mean_j:.1f} cm, cahaya={mean_c:.1f}%",
                "r": 255,
                "g": 255,
                "b": 255,
                "brightness": 255,
                "adaptive_white": True,
                "buzzer_on": False,
                "buzzer_mode": "off",
            }
        else:
            profiles[cid_int] = {
                "status": f"Cluster {cid_int}",
                "class_name": f"Cluster {cid_int}",
                "description": f"Di Meja - Cahaya Cukup (Terang) | mean jarak={mean_j:.1f} cm, cahaya={mean_c:.1f}%",
                "r": 0,
                "g": 0,
                "b": 0,
                "brightness": 0,
                "adaptive_white": False,
                "buzzer_on": False,
                "buzzer_mode": "off",
            }
    return profiles


def train_and_save_model(
    include_live: bool = True,
    verbose: bool = True,
    next_retrain_sec: float | None = None,
) -> dict:
    df_base = load_base_dataset(DATASET_PATH)
    df_live = load_live_dataset(LIVE_CSV_PATH) if include_live else pd.DataFrame(columns=df_base.columns)

    df_all = (
        pd.concat([df_base, df_live], ignore_index=True)
        if not df_live.empty
        else df_base.copy()
    )

    scaler = StandardScaler()
    X = df_all[FEATURES]
    X_scaled = scaler.fit_transform(X)

    init_scaled = scaler.transform(pd.DataFrame(ANCHOR_CENTERS_ORIG, columns=FEATURES))
    kmeans = KMeans(n_clusters=4, init=init_scaled, n_init=1, random_state=42)
    kmeans.fit(X_scaled)

    pipeline = Pipeline([("scaler", scaler), ("cluster", kmeans)])
    df_all["cluster"] = kmeans.labels_

    sil = float(silhouette_score(X_scaled, df_all["cluster"]))
    dbi = float(davies_bouldin_score(X_scaled, df_all["cluster"]))
    chi = float(calinski_harabasz_score(X_scaled, df_all["cluster"]))

    centers_orig = scaler.inverse_transform(kmeans.cluster_centers_)
    cluster_profiles = build_cluster_profiles(df_all)

    # Berapa data live yang "pindah cluster" setelah model belajar ulang
    n_reassigned = 0
    if not df_live.empty and "old_cluster" in df_all.columns:
        live_part = df_all.iloc[len(df_base):]
        known = live_part["old_cluster"].notna()
        n_reassigned = int((live_part.loc[known, "old_cluster"].astype(int) != live_part.loc[known, "cluster"]).sum())

    version = next_model_version()
    trained_at = datetime.now(WIB)
    next_at = trained_at + timedelta(seconds=next_retrain_sec) if next_retrain_sec else None
    counts = df_all["cluster"].value_counts()

    bundle = {
        "pipeline": pipeline,
        "features": FEATURES,
        "centers_orig": centers_orig,
        "profiles": cluster_profiles,
        "metrics": {
            "silhouette": sil,
            "davies_bouldin": dbi,
            "calinski_harabasz": chi,
        },
        "n_base_rows": len(df_base),
        "n_live_rows": len(df_live),
        "n_reassigned": n_reassigned,
        "version": version,
        "trained_at": trained_at.isoformat(),
        "dataset": DATASET_PATH.name,
        "ldr_inverted": False,
    }

    tmp_path = MODEL_OUTPUT_PATH.with_suffix(".joblib.tmp")
    joblib.dump(bundle, tmp_path)
    os.replace(tmp_path, MODEL_OUTPUT_PATH)

    history_row = {
        "version": version,
        "trained_at": trained_at.strftime("%Y-%m-%d %H:%M:%S"),
        "next_retrain_at": next_at.strftime("%Y-%m-%d %H:%M:%S") if next_at else "",
        "n_base": len(df_base),
        "n_live": len(df_live),
        "n_total": len(df_all),
        "silhouette": round(sil, 4),
        "davies_bouldin": round(dbi, 4),
        "calinski_harabasz": round(chi, 2),
        "n_reassigned": n_reassigned,
    }
    for i in range(N_CLUSTERS):
        history_row[f"c{i}_jarak"] = round(float(centers_orig[i, 0]), 2)
        history_row[f"c{i}_cahaya"] = round(float(centers_orig[i, 1]), 2)
        history_row[f"c{i}_count"] = int(counts.get(i, 0))
    append_history_row(history_row)

    if verbose:
        print(
            f"=== K-MEANS CLUSTERING (data_lama={len(df_base)}, data_baru={len(df_live)}, total={len(df_all)}) ==="
        )
        print(df_all.groupby("cluster")[FEATURES].agg(["count", "min", "mean", "max"]))
        print(f"\nSilhouette Score       : {sil:.4f}")
        print(f"Davies-Bouldin Index   : {dbi:.4f}")
        print(f"Calinski-Harabasz Index: {chi:.2f}")
        print("\n=== PEMETAAN CLUSTER -> AKTUATOR ESP32 ===")
        for cid in sorted(cluster_profiles):
            p = cluster_profiles[cid]
            print(
                f"Cluster {cid}: {p['description']} | "
                f"RGB=({p['r']},{p['g']},{p['b']}) "
                f"adaptive_white={p['adaptive_white']} | buzzer={p['buzzer_mode']}"
            )
        print(f"\nModel v{version} disimpan ke '{MODEL_OUTPUT_PATH.name}' (riwayat: '{HISTORY_PATH.name}')")

    return bundle


if __name__ == "__main__":
    train_and_save_model(include_live=True, verbose=True)
