import os
import time
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

CSV_FILE = "data.csv"
POLL_INTERVAL_SEC = 1.5
DISTANCE_LIMIT_CM = 70.0
DARK_LIGHT_LIMIT = 50.0

REQUIRED_COLS = [
    "jarak",
    "Intensitas_cahaya",
    "isBuzzing",
    "LEDisON",
    "Date",
    "Time",
]

st.set_page_config(
    page_title="ESP32 Study Tracker (CSV)",
    page_icon="📊",
    layout="wide",
)

st.title("ESP32 Study Tracker Dashboard")
st.caption(f"Live CSV monitor reading `{CSV_FILE}`")


def get_file_mtime(filepath: str) -> float:
    return os.path.getmtime(filepath) if os.path.exists(filepath) else 0.0


def load_csv_data(filepath: str) -> pd.DataFrame:
    if not os.path.exists(filepath) or os.path.getsize(filepath) == 0:
        return pd.DataFrame(columns=REQUIRED_COLS)

    df = pd.read_csv(filepath)
    for col in REQUIRED_COLS:
        if col not in df.columns:
            df[col] = 0 if col in ("jarak", "Intensitas_cahaya", "isBuzzing", "LEDisON") else ""

    df = df[REQUIRED_COLS].copy()
    df["jarak"] = pd.to_numeric(df["jarak"], errors="coerce")
    df["Intensitas_cahaya"] = pd.to_numeric(df["Intensitas_cahaya"], errors="coerce")
    df["isBuzzing"] = pd.to_numeric(df["isBuzzing"], errors="coerce").fillna(0).astype(int)
    df["LEDisON"] = pd.to_numeric(df["LEDisON"], errors="coerce").fillna(0).astype(int)
    df["Date"] = df["Date"].astype(str)
    df["Time"] = df["Time"].astype(str)

    df["timestamp"] = pd.to_datetime(
        df["Date"] + " " + df["Time"],
        errors="coerce",
    )
    df = df.dropna(subset=["timestamp", "jarak", "Intensitas_cahaya"])
    return df.sort_values("timestamp").reset_index(drop=True)


current_mtime = get_file_mtime(CSV_FILE)
df = load_csv_data(CSV_FILE)

if df.empty:
    st.info(f"Waiting for rows in `{CSV_FILE}`")
else:
    latest = df.iloc[-1]
    cahaya_val = float(latest["Intensitas_cahaya"])
    kondisi_cahaya = "Gelap" if cahaya_val < DARK_LIGHT_LIMIT else "Terang"

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Jarak (cm)", f"{float(latest['jarak']):.1f} cm")
    c2.metric("Intensitas_cahaya (%)", f"{cahaya_val:.1f} %", delta=kondisi_cahaya)
    c3.metric("isBuzzing", "ON (1)" if int(latest["isBuzzing"]) == 1 else "OFF (0)")
    c4.metric("LEDisON", "ON (1)" if int(latest["LEDisON"]) == 1 else "OFF (0)")
    c5.metric("Timestamp", f"{latest['Date']} {latest['Time']}")

    g1, g2 = st.columns(2)

    with g1:
        fig_jarak = go.Figure()
        fig_jarak.add_trace(
            go.Scatter(
                x=df["timestamp"],
                y=df["jarak"],
                mode="lines+markers",
                name="jarak (cm)",
            )
        )
        fig_jarak.add_hline(y=DISTANCE_LIMIT_CM, line_dash="dash", annotation_text="Batas 70 cm")
        fig_jarak.update_layout(
            title="Jarak Over Time",
            xaxis_title="Time",
            yaxis_title="jarak (cm)",
            template="plotly_white",
            height=340,
        )
        st.plotly_chart(fig_jarak, use_container_width=True)

    with g2:
        fig_cahaya = go.Figure()
        fig_cahaya.add_trace(
            go.Scatter(
                x=df["timestamp"],
                y=df["Intensitas_cahaya"],
                mode="lines+markers",
                name="Intensitas_cahaya (%)",
            )
        )
        fig_cahaya.add_hline(y=DARK_LIGHT_LIMIT, line_dash="dash", annotation_text="Ambang Gelap 50%")
        fig_cahaya.update_layout(
            title="Intensitas_cahaya Over Time",
            xaxis_title="Time",
            yaxis_title="Intensitas_cahaya (%)",
            template="plotly_white",
            height=340,
            yaxis={"range": [0, 105]},
        )
        st.plotly_chart(fig_cahaya, use_container_width=True)

    t1, t2 = st.columns(2)
    df_desc = df.drop(columns=["timestamp"]).iloc[::-1]

    with t1:
        st.subheader("Buzzer Active Log (isBuzzing = 1)")
        st.dataframe(df_desc[df_desc["isBuzzing"] == 1], use_container_width=True, hide_index=True)

    with t2:
        st.subheader("LED Active Log (LEDisON = 1)")
        st.dataframe(df_desc[df_desc["LEDisON"] == 1], use_container_width=True, hide_index=True)

    st.subheader("All CSV Records")
    st.dataframe(df_desc, use_container_width=True, hide_index=True)

time.sleep(POLL_INTERVAL_SEC)
if get_file_mtime(CSV_FILE) != current_mtime:
    st.rerun()
else:
    st.rerun()