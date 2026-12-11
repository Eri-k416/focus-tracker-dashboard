import pandas as pd
import joblib
from sklearn.model_selection import train_test_split
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import (
    accuracy_score,
    precision_score,
    recall_score,
    f1_score,
    confusion_matrix,
    classification_report,
)

# 1. Baca dataset CSV
df = pd.read_csv("dataset_belajar.csv")

# 2. Bersihkan nilai kosong & jarak di luar batas wajar
df = df.dropna()
df = df[(df["jarak_cm"] >= 2) & (df["jarak_cm"] <= 350)]

print(f"Total data valid: {len(df)} baris")
print("\nJumlah data per kelas:")
print(df["label"].value_counts())

# 3. Pisahkan fitur sensor (X) dan target label (y)
X = df[["jarak_cm", "cahaya_persen"]]
y = df["label"]

# 4. Bagi data: 80% Training, 20% Testing
X_train, X_test, y_train, y_test = train_test_split(
    X, y, test_size=0.2, random_state=42, stratify=y
)

# 5. Latih model Random Forest
model = RandomForestClassifier(n_estimators=100, random_state=42)
model.fit(X_train, y_train)

# 6. Evaluasi performa model
y_pred = model.predict(X_test)

print("\n=== HASIL EVALUASI MODEL (SCREENSHOT UNTUK LAPORAN) ===")
print(f"Accuracy  : {accuracy_score(y_test, y_pred):.4f}")
print(f"Precision : {precision_score(y_test, y_pred, average='weighted'):.4f}")
print(f"Recall    : {recall_score(y_test, y_pred, average='weighted'):.4f}")
print(f"F1-Score  : {f1_score(y_test, y_pred, average='weighted'):.4f}")

print("\nConfusion Matrix:")
print(confusion_matrix(y_test, y_pred))

print("\nClassification Report:")
print(classification_report(y_test, y_pred))

# 7. Simpan model terlatih ke file .pkl
joblib.dump(model, "model_study_desk.pkl")
print("Model berhasil disimpan sebagai 'model_study_desk.pkl'")