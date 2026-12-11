from pathlib import Path

import joblib
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

BASE_DIR = Path(__file__).resolve().parent
CSV_FILE = BASE_DIR / "data.csv"
BASE_DATASET_FILE = BASE_DIR / "data2.csv"
MODEL_FILE = BASE_DIR / "buzzer_kmeans_model.joblib"
HISTORY_FILE = BASE_DIR / "model_history.csv"

REFRESH_EVERY_SEC = 1.5
LIVE_WINDOW_POINTS = 60
RECENT_NEW_POINTS = 15

REQUIRED_COLS = [
    "jarak",
    "Intensitas_cahaya",
    "isBuzzing",
    "LEDisON",
    "cluster",
    "status",
    "Date",
    "Time",
]

OLD_CLUSTER_COLORS = {
    0: "rgba(230, 126, 34, 0.35)",   # Cluster 0 (data lama)
    1: "rgba(46, 204, 113, 0.35)",   # Cluster 1 (data lama)
    2: "rgba(241, 196, 15, 0.35)",   # Cluster 2 (data lama)
    3: "rgba(231, 76, 60, 0.35)",    # Cluster 3 (data lama)
}

CLUSTER_MEANINGS = {
    0: "Kejauhan + Gelap (Buzzer & LED ON)",
    1: "Di Meja - Cahaya Cukup",
    2: "Di Meja - Kurang Cahaya (LED ON)",
    3: "Kejauhan + Terang (Buzzer ON)",
}

st.set_page_config(
    page_title="Smart Study Desk & Focus Monitor (AIoT)",
    page_icon="ðŸ“Š",
    layout="wide",
)

st.title("Smart Study Desk & Focus Monitor (AIoT)")
st.caption(
    f"Live Incremental K-Means Clustering â€” data baru di `{CSV_FILE.name}` ikut dipelajari ulang ke dalam model "
    "(Skala LDR live: mendekati 0% = Gelap/Redup)"
)

show_full_history = st.checkbox(
    f"Tampilkan seluruh riwayat waktu (default: {LIVE_WINDOW_POINTS} data live terakhir agar update per 2 detik terlihat jelas)",
    value=False,
)


@st.cache_data(show_spinner=False)
def load_base_training_points(filepath_str: str) -> pd.DataFrame:
    path = Path(filepath_str)
    if not path.exists():
        return pd.DataFrame(columns=["jarak", "Intensitas_cahaya"])
    raw = pd.read_csv(path)
    return pd.DataFrame(
        {
            "jarak": pd.to_numeric(raw["jarak"], errors="coerce"),
            "Intensitas_cahaya": (
                (pd.to_numeric(raw["Intensitas_cahaya"], errors="coerce") / 1023.0) * 100.0
            ).clip(0.0, 100.0),
        }
    ).dropna()


def load_model_bundle(filepath: Path):
    if not filepath.exists():
        return None
    try:
        return joblib.load(filepath)
    except Exception:
        return None


def load_model_history(filepath: Path) -> pd.DataFrame:
    if not filepath.exists() or filepath.stat().st_size == 0:
        return pd.DataFrame()
    try:
        hist = pd.read_csv(filepath)
    except Exception:
        return pd.DataFrame()
    hist["trained_at"] = pd.to_datetime(hist["trained_at"], errors="coerce")
    hist["next_retrain_at"] = pd.to_datetime(hist["next_retrain_at"], errors="coerce")
    return hist.dropna(subset=["trained_at"]).sort_values("version").reset_index(drop=True)


def render_learning_panel(hist: pd.DataFrame):
    st.subheader("🧠 Progres Belajar Model K-Means")
    if hist.empty:
        st.info("Belum ada riwayat belajar. Jalankan `python receiver.py`; model belajar saat start lalu tiap 2 menit.")
        return

    last = hist.iloc[-1]
    prev = hist.iloc[-2] if len(hist) > 1 else None
    now = pd.Timestamp.now(tz="Asia/Jakarta").tz_localize(None)

    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Versi Model", f"v{int(last['version'])}", delta=f"Belajar {last['trained_at']:%H:%M:%S}")

    next_at = last["next_retrain_at"]
    if pd.notna(next_at):
        remaining = (next_at - now).total_seconds()
        interval = max(1.0, (next_at - last["trained_at"]).total_seconds())
        if remaining > 0:
            m2.metric("Belajar Ulang Dalam", f"{int(remaining // 60):02d}:{int(remaining % 60):02d}")
        else:
            m2.metric("Belajar Ulang Dalam", "Sedang belajar..." if remaining > -30 else "receiver mati?")
        progress = min(1.0, max(0.0, 1.0 - remaining / interval))
    else:
        m2.metric("Belajar Ulang Dalam", "manual")
        progress = None

    new_live = int(last["n_live"] - prev["n_live"]) if prev is not None else int(last["n_live"])
    m3.metric("Data Baru Dipelajari", f"{int(last['n_live'])} baris", delta=f"+{new_live} sejak versi lalu")

    sil_delta = float(last["silhouette"] - prev["silhouette"]) if prev is not None else None
    m4.metric(
        "Silhouette Score",
        f"{float(last['silhouette']):.4f}",
        delta=f"{sil_delta:+.4f}" if sil_delta is not None else None,
        help="Makin mendekati 1 = cluster makin terpisah rapi",
    )
    m5.metric(
        "Data Pindah Cluster",
        f"{int(last['n_reassigned'])} titik",
        help="Data live yang labelnya berubah setelah model belajar ulang",
    )

    if progress is not None:
        st.progress(progress, text="Menuju pembaruan model berikutnya")

    if len(hist) < 2:
        st.caption("Grafik perubahan model muncul setelah minimal 2 versi.")
        return

    h1, h2 = st.columns(2)
    with h1:
        fig_sil = go.Figure()
        fig_sil.add_trace(
            go.Scatter(
                x=[f"v{int(v)}" for v in hist["version"]],
                y=hist["silhouette"],
                mode="lines+markers",
                name="Silhouette",
            )
        )
        fig_sil.update_layout(
            title="Kualitas Cluster per Versi (Silhouette)",
            xaxis_title="Versi model",
            yaxis_title="Silhouette score",
            template="plotly_white",
            height=300,
        )
        st.plotly_chart(fig_sil, width="stretch")
    with h2:
        fig_cnt = go.Figure()
        for cid in range(4):
            col = f"c{cid}_count"
            if col in hist.columns:
                fig_cnt.add_trace(
                    go.Bar(
                        x=[f"v{int(v)}" for v in hist["version"]],
                        y=hist[col],
                        name=f"Cluster {cid}",
                        marker_color=OLD_CLUSTER_COLORS.get(cid, "#999").replace("0.35", "0.9"),
                    )
                )
        fig_cnt.update_layout(
            title="Jumlah Data per Cluster per Versi",
            xaxis_title="Versi model",
            yaxis_title="Jumlah data",
            barmode="stack",
            template="plotly_white",
            height=300,
        )
        st.plotly_chart(fig_cnt, width="stretch")


def load_csv_data(filepath: Path) -> pd.DataFrame:
    if not filepath.exists() or filepath.stat().st_size == 0:
        return pd.DataFrame(columns=REQUIRED_COLS)

    try:
        df = pd.read_csv(filepath)
    except pd.errors.EmptyDataError:
        return pd.DataFrame(columns=REQUIRED_COLS)

    for col in REQUIRED_COLS:
        if col not in df.columns:
            if col in ("jarak", "Intensitas_cahaya", "isBuzzing", "LEDisON"):
                df[col] = 0
            elif col == "cluster":
                df[col] = -1
            elif col == "status":
                df[col] = "Unknown"
            else:
                df[col] = ""

    df = df[REQUIRED_COLS].copy()
    df["jarak"] = pd.to_numeric(df["jarak"], errors="coerce")
    df["Intensitas_cahaya"] = pd.to_numeric(df["Intensitas_cahaya"], errors="coerce")
    df["isBuzzing"] = pd.to_numeric(df["isBuzzing"], errors="coerce").fillna(0).astype(int)
    df["LEDisON"] = pd.to_numeric(df["LEDisON"], errors="coerce").fillna(0).astype(int)
    df["cluster"] = pd.to_numeric(df["cluster"], errors="coerce").fillna(-1).astype(int)
    df["status"] = df["status"].astype(str)
    df["Date"] = df["Date"].astype(str)
    df["Time"] = df["Time"].astype(str)

    df["timestamp"] = pd.to_datetime(
        df["Date"] + " " + df["Time"],
        errors="coerce",
    )
    df = df.dropna(subset=["timestamp", "jarak", "Intensitas_cahaya"])
    return df.reset_index(drop=True)


@st.fragment(run_every=REFRESH_EVERY_SEC)
def render_live_dashboard():
    df = load_csv_data(CSV_FILE)
    bundle = load_model_bundle(MODEL_FILE)

    if df.empty:
        st.info(f"Menunggu data live dari ESP32 & `receiver.py` di `{CSV_FILE.name}`...")
        return

    latest = df.iloc[-1]
    cahaya_val = float(latest["Intensitas_cahaya"])
    jarak_val = float(latest["jarak"])
    status_str = str(latest["status"])
    cluster_id = int(latest["cluster"])

    n_learned_live = bundle.get("n_live_rows", 0) if isinstance(bundle, dict) else 0

    c1, c2, c3, c4, c5, c6 = st.columns(6)
    cluster_desc = CLUSTER_MEANINGS.get(cluster_id, status_str)
    c1.metric("K-Means Cluster", f"Cluster {cluster_id}", delta=cluster_desc)
    c2.metric("Jarak (cm)", f"{jarak_val:.1f} cm")
    c3.metric("Intensitas Cahaya", f"{cahaya_val:.0f} %", help="Skala LDR live: mendekati 0% = gelap/redup")
    c4.metric("Buzzer", "ON (1)" if int(latest["isBuzzing"]) == 1 else "OFF (0)")
    c5.metric("LED RGB", "ON (1)" if int(latest["LEDisON"]) == 1 else "OFF (0)")
    c6.metric(
        "Update Terakhir",
        f"{latest['Time']}",
        delta=f"Dipelajari model: +{n_learned_live} data baru",
    )

    render_learning_panel(load_model_history(HISTORY_FILE))
    st.divider()

    df_plot = df if show_full_history else df.tail(LIVE_WINDOW_POINTS).reset_index(drop=True)
    x_labels = (
        df_plot["timestamp"]
        if show_full_history
        else [f"{t} (#{i})" for i, t in zip(df_plot.index + max(1, len(df) - len(df_plot) + 1), df_plot["Time"])]
    )

    g1, g2 = st.columns(2)

    with g1:
        fig_jarak = go.Figure()
        fig_jarak.add_trace(
            go.Scatter(
                x=x_labels,
                y=df_plot["jarak"],
                mode="lines+markers",
                name="jarak (cm)",
                text=df_plot["status"],
                hovertemplate="Waktu: %{x}<br>Jarak: %{y:.1f} cm<br>Cluster: %{text}<extra></extra>",
            )
        )
        fig_jarak.update_layout(
            title="Jarak Ultrasonik Over Time (Live Constant 2s)",
            xaxis_title="Time",
            yaxis_title="jarak (cm)",
            template="plotly_white",
            height=340,
            xaxis={"tickangle": -30, "nticks": 10},
        )
        st.plotly_chart(fig_jarak, width="stretch")

    with g2:
        fig_cahaya = go.Figure()
        fig_cahaya.add_trace(
            go.Scatter(
                x=x_labels,
                y=df_plot["Intensitas_cahaya"],
                mode="lines+markers",
                name="cahaya (%)",
                text=df_plot["status"],
                hovertemplate="Waktu: %{x}<br>LDR: %{y:.0f}% (0%=Gelap)<br>Cluster: %{text}<extra></extra>",
            )
        )
        fig_cahaya.update_layout(
            title="Pembacaan LDR Over Time (0% = Gelap/Redup)",
            xaxis_title="Time",
            yaxis_title="Intensitas_cahaya (%)",
            template="plotly_white",
            height=340,
            yaxis={"range": [-2, 105]},
            xaxis={"tickangle": -30, "nticks": 10},
        )
        st.plotly_chart(fig_cahaya, width="stretch")

    # =========================================================================
    # SCATTER PLOT CLUSTERING: DATA LAMA vs DATA BARU MASUK (BEDA WARNA)
    # =========================================================================
    fig_cluster = go.Figure()
    df_base = load_base_training_points(str(BASE_DATASET_FILE))
    pipe = bundle.get("pipeline") if isinstance(bundle, dict) else None

    # 1. Plot Data Lama (data2.csv + riwayat live lama) dengan warna lembut per cluster
    df_old_live = df.iloc[:-RECENT_NEW_POINTS].copy() if len(df) > RECENT_NEW_POINTS else pd.DataFrame()
    if pipe is not None and not df_base.empty:
        base_copy = df_base.copy()
        base_copy["cluster"] = pipe.predict(base_copy[["jarak", "Intensitas_cahaya"]])
        if not df_old_live.empty:
            old_live_pts = pd.DataFrame(
                {
                    "jarak": df_old_live["jarak"].clip(upper=200.0),
                    "Intensitas_cahaya": df_old_live["Intensitas_cahaya"],
                    "cluster": df_old_live["cluster"],
                }
            )
            all_old = pd.concat([base_copy, old_live_pts], ignore_index=True)
        else:
            all_old = base_copy

        for cid in sorted(all_old["cluster"].unique()):
            grp = all_old[all_old["cluster"] == cid]
            fig_cluster.add_trace(
                go.Scatter(
                    x=grp["jarak"],
                    y=grp["Intensitas_cahaya"],
                    mode="markers",
                    name=f"Data Lama - Cluster {int(cid)}",
                    marker={
                        "size": 7,
                        "color": OLD_CLUSTER_COLORS.get(int(cid), "rgba(149,165,166,0.35)"),
                    },
                    hovertemplate=(
                        f"<b>Data Lama (Cluster {int(cid)})</b><br>"
                        "Jarak: %{x:.1f} cm<br>Cahaya: %{y:.1f}%<extra></extra>"
                    ),
                )
            )

    # 2. Plot Data Baru Masuk (RECENT_NEW_POINTS terakhir) dengan warna MAGENTA kontras
    df_new = df.tail(RECENT_NEW_POINTS).copy()
    df_new["jarak_display"] = df_new["jarak"].clip(upper=200.0)
    if len(df_new) > 1:
        df_recent_prev = df_new.iloc[:-1]
        fig_cluster.add_trace(
            go.Scatter(
                x=df_recent_prev["jarak_display"],
                y=df_recent_prev["Intensitas_cahaya"],
                mode="markers",
                name=f"Data Baru Masuk ({len(df_recent_prev)} titik terakhir)",
                text=df_recent_prev["status"] + " @ " + df_recent_prev["Time"],
                customdata=df_recent_prev["jarak"],
                marker={
                    "size": 11,
                    "symbol": "diamond",
                    "color": "#ff007f",
                    "line": {"width": 1.5, "color": "#ffffff"},
                },
                hovertemplate=(
                    "<b>DATA BARU MASUK</b><br>%{text}<br>"
                    "Jarak asli: %{customdata:.1f} cm<br>Cahaya: %{y:.0f}%<extra></extra>"
                ),
            )
        )

    # 3. Plot 1 Titik Live PALING TERAKHIR dengan warna CYAN BINTANG besar
    last_pt = df_new.iloc[-1:]
    fig_cluster.add_trace(
        go.Scatter(
            x=last_pt["jarak_display"],
            y=last_pt["Intensitas_cahaya"],
            mode="markers",
            name="Titik Live Paling Baru",
            text=last_pt["status"] + " @ " + last_pt["Time"],
            customdata=last_pt["jarak"],
            marker={
                "size": 17,
                "symbol": "star",
                "color": "#00f5d4",
                "line": {"width": 2, "color": "#111111"},
            },
            hovertemplate=(
                "<b>TITIK PALING BARU</b><br>%{text}<br>"
                "Jarak asli: %{customdata:.1f} cm<br>Cahaya: %{y:.0f}%<extra></extra>"
            ),
        )
    )

    # 4. Jejak pergerakan centroid antar versi model (bukti model terus belajar)
    hist = load_model_history(HISTORY_FILE)
    if len(hist) > 1:
        for cid in range(4):
            jx, cy = f"c{cid}_jarak", f"c{cid}_cahaya"
            if jx in hist.columns and cy in hist.columns:
                fig_cluster.add_trace(
                    go.Scatter(
                        x=hist[jx],
                        y=hist[cy],
                        mode="lines+markers",
                        name=f"Jejak Centroid C{cid}",
                        line={"dash": "dot", "width": 2, "color": "#34495e"},
                        marker={"size": 5, "color": "#34495e"},
                        text=[f"v{int(v)}" for v in hist["version"]],
                        hovertemplate=f"<b>Centroid C{cid}</b> %{{text}}<br>Jarak: %{{x:.1f}} cm<br>Cahaya: %{{y:.1f}}%<extra></extra>",
                        showlegend=(cid == 0),
                        legendgroup="jejak",
                    )
                )

    # 5. Plot Centroid K-Means yang terus diperbarui
    centers = bundle.get("centers_orig") if isinstance(bundle, dict) else None
    if centers is not None:
        fig_cluster.add_trace(
            go.Scatter(
                x=centers[:, 0],
                y=centers[:, 1],
                mode="markers+text",
                name="Centroid K-Means",
                text=[f"C{i}" for i in range(len(centers))],
                textposition="top center",
                marker={
                    "size": 14,
                    "symbol": "x",
                    "color": "#ffffff",
                    "line": {"width": 2, "color": "#000000"},
                },
                hovertemplate="<b>Centroid %{text}</b><br>Jarak: %{x:.1f} cm<br>Cahaya: %{y:.1f}%<extra></extra>",
            )
        )

    fig_cluster.update_layout(
        title="Peta K-Means Cluster: Data Lama vs Data Baru Masuk (Re-learning Aktif)",
        xaxis_title="Jarak (cm, tampilan dibatasi <=200 cm agar proporsional)",
        yaxis_title="Intensitas_cahaya (0% = Gelap)",
        template="plotly_white",
        height=400,
        yaxis={"range": [-5, 105]},
    )
    st.plotly_chart(fig_cluster, width="stretch")

    t1, t2 = st.columns(2)
    df_desc = df.drop(columns=["timestamp"]).iloc[::-1]

    with t1:
        st.subheader("Buzzer Active Log (isBuzzing = 1)")
        st.dataframe(df_desc[df_desc["isBuzzing"] == 1], width="stretch", hide_index=True)

    with t2:
        st.subheader("LED Active Log (LEDisON = 1)")
        st.dataframe(df_desc[df_desc["LEDisON"] == 1], width="stretch", hide_index=True)

    st.subheader("All CSV Records")
    st.dataframe(df_desc, width="stretch", hide_index=True)


render_live_dashboard()
