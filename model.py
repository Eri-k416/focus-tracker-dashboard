import joblib
import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

df = pd.read_csv("data2.csv")
features = ["jarak", "Intensitas_cahaya"]

pipeline = Pipeline([
    ("scaler", StandardScaler()),
    ("cluster", KMeans(n_clusters=4, random_state=42, n_init=10)),
])
pipeline.fit(df[features])

# Convert cluster centers back to original units (jarak, Intensitas_cahaya)
centers_orig = pipeline.named_steps["scaler"].inverse_transform(
    pipeline.named_steps["cluster"].cluster_centers_
)

df["cluster"] = pipeline.predict(df[features])
summary = df.groupby("cluster")[["jarak", "Intensitas_cahaya", "isBuzzing"]].mean()
print(summary)

# Example: customize brightness (0-255 PWM or 0-100%) and explanation per cluster_id
# after checking `summary` from your actual data2.csv fit.
cluster_profiles = {
    0: {
        "class_name": "Cluster 0",
        "buzzer_on": False,
        "brightness": 0,
        "description": "Inspect `summary` to assign physical meaning (e.g., Safe / Far).",
    },
    1: {
        "class_name": "Cluster 1",
        "buzzer_on": True,
        "brightness": 90,
        "description": "Inspect `summary` to assign physical meaning (e.g., Moderate Alert).",
    },
    2: {
        "class_name": "Cluster 2",
        "buzzer_on": True,
        "brightness": 180,
        "description": "Inspect `summary` to assign physical meaning (e.g., High Alert).",
    },
    3: {
        "class_name": "Cluster 3",
        "buzzer_on": True,
        "brightness": 255,
        "description": "Inspect `summary` to assign physical meaning (e.g., Critical / Near).",
    },
}

joblib.dump(
    {
        "pipeline": pipeline,
        "features": features,
        "centers_orig": centers_orig,
        "profiles": cluster_profiles,
    },
    "buzzer_kmeans_model.joblib",
)