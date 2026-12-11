import serial
import csv
import os
import time

# === KONFIGURASI ===
PORT = "COM23"        # Ganti sesuai port ESP32 di Device Manager / Arduino IDE (Linux: "/dev/ttyUSB0")
BAUD_RATE = 115200
CSV_FILE = "dataset_belajar.csv"
TARGET_BARIS = 50    # Otomatis berhenti setelah 50 baris per kelas

# Buat file CSV beserta header jika belum ada
if not os.path.exists(CSV_FILE):
    with open(CSV_FILE, mode="w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["jarak_cm", "cahaya_persen", "label"])

ser = serial.Serial(PORT, BAUD_RATE, timeout=1)
time.sleep(2)  # Tunggu ESP32 selesai reset saat serial dibuka

print("=== PEREKAM DATASET OTOMATIS (ESP32 -> CSV) ===")
print("1 : Fokus_Ideal")
print("2 : Kurang_Cahaya")
print("3 : Terlalu_Dekat")
print("4 : Meninggalkan_Meja")
print("q : Keluar")

try:
    while True:
        pilihan = input("\nPilih kelas untuk direkam (1/2/3/4/q): ").strip()
        if pilihan.lower() == "q":
            break
        if pilihan not in ["1", "2", "3", "4"]:
            print("Pilihan tidak valid.")
            continue

        # Bersihkan buffer lama lalu kirim perintah mulai ke ESP32
        ser.reset_input_buffer()
        ser.write(pilihan.encode())
        print(f"Mulai merekam {TARGET_BARIS} baris... Posisikan diri sesuai skenario!")

        count = 0
        with open(CSV_FILE, mode="a", newline="") as f:
            writer = csv.writer(f)
            while count < TARGET_BARIS:
                line = ser.readline().decode("utf-8", errors="ignore").strip()
                parts = line.split(",")

                # Filter agar hanya baris data CSV valid (jarak,cahaya,label) yang disimpan
                if len(parts) == 3 and parts[0] != "jarak_cm":
                    try:
                        float(parts[0])  # Pastikan kolom pertama angka (bukan teks menu)
                        int(parts[1])    # Pastikan kolom kedua angka
                        writer.writerow(parts)
                        count += 1
                        print(f"[{count}/{TARGET_BARIS}] {line}")
                    except ValueError:
                        continue

        # Kirim perintah STOP ('0') ke ESP32
        ser.write(b"0")
        print(f"Selesai! {TARGET_BARIS} baris berhasil ditambahkan ke {CSV_FILE}.")

finally:
    ser.write(b"0")
    ser.close()
    print("Koneksi Serial ditutup.")