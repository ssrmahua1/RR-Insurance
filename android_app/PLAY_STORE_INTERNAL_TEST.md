# Google Play Store (Internal Testing) Guide — For Advanced Protection Program

Google's **Advanced Protection Program** blocks sideloaded `.apk` files, but **allows** apps installed from **Google Play Store (Internal Testing)**.

## 1. Generate a Release Keystore (One-Time)
Run on any machine with Java (`keytool`):
```bash
keytool -genkey -v -keystore release-keystore.jks -keyalg RSA -keysize 2048 -validity 10000 -alias rr_key
```
Convert it to Base64 (to store safely in GitHub Secrets):
```bash
base64 -i release-keystore.jks | pbcopy   # macOS (copies to clipboard)
```

## 2. Add 4 GitHub Repository Secrets
In your GitHub repo -> **Settings -> Secrets and variables -> Actions -> New repository secret**:
- `KEYSTORE_BASE64`: Paste the Base64 string of `release-keystore.jks`
- `KEYSTORE_PASSWORD`: Your keystore password
- `KEY_ALIAS`: `rr_key`
- `KEY_PASSWORD`: Your key password

## 3. Build Signed `.aab` via GitHub Actions
Run **Actions -> Build Android APK & Play Store AAB**.
Download **`RR-Insurance-Suite-PlayStore-AAB`** (`app-release.aab`).

## 4. Upload to Play Console Internal Testing
1. Open [Google Play Console](https://play.google.com/console) -> **Create app** (`RR Insurance Suite`).
2. Go to **Testing -> Internal testing -> Create new release**.
3. Upload `app-release.aab`, add your Gmail under **Testers**, and open the **Opt-in URL** on your Android phone to install directly from Google Play Store.
