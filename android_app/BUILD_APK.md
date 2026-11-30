# Build RR Insurance Suite Android APK

## Backup File Location on Android
- Every entry, update, and manual delete automatically saves and overwrites:
  `Android/data/com.rrenterprises.insurancesuite/files/Documents/RR_Insurance_Backups/RR_Insurance_Backup.zip`
- You can also import/restore `.zip` backups or export `.xlsx` files directly inside the app.

## Option A: Build with Android Studio (Local)
1. Install **Android Studio** (includes Android SDK 34 & Gradle).
2. Run `./sync_python.sh` if you edited any `.py` or `.html` files in the root folder.
3. Open the `android_app/` folder in Android Studio.
4. Wait for Gradle Sync (Chaquopy will bundle Python 3.11 + `openpyxl`).
5. Click **Build -> Build Bundle(s) / APK(s) -> Build APK(s)**.
6. Output APK: `android_app/app/build/outputs/apk/debug/app-debug.apk`.

## Option B: Build in Cloud via GitHub Actions (No Android Studio Needed)
1. Push this folder to a GitHub repository.
2. Open the **Actions** tab -> **Build Android APK** -> **Run workflow**.
3. Download **RR-Insurance-Suite-APK** (`app-debug.apk`) and install it on your Android phone.
