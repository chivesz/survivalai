# Trusting the SurvivalAI certificate

With HTTPS enabled, Caddy runs a private certificate authority on the server. Browsers warn about it until each device trusts its root certificate. You do this once per device.

Download the certificate from `http://<server-ip>/survivalai-root.crt` (plain HTTP, so it works before trust is set up). The dashboard also links to it. On the server it is at `/srv/survivalai/caddy/data/caddy/pki/authorities/local/root.crt`.

## Windows

1. Double-click `survivalai-root.crt` and choose Install Certificate.
2. Select Local Machine, then "Place all certificates in the following store".
3. Browse to Trusted Root Certification Authorities and finish.
4. Restart the browser. Firefox uses its own store: Settings, Privacy & Security, Certificates, View Certificates, Authorities, Import.

## macOS

1. Double-click the file to add it to Keychain Access (System keychain).
2. Open it, expand Trust, and set "When using this certificate" to Always Trust.

## iPhone and iPad

1. Open the download link in Safari and allow the profile download.
2. Settings, General, VPN & Device Management: install the profile.
3. Settings, General, About, Certificate Trust Settings: turn on full trust for the SurvivalAI root.

## Android

1. Download the file.
2. Settings, Security (or Security & privacy), More security settings, Encryption & credentials, Install a certificate, CA certificate.
3. Select the file. Menu names vary by manufacturer; search Settings for "CA certificate".

## Linux

```
sudo cp survivalai-root.crt /usr/local/share/ca-certificates/ && sudo update-ca-certificates
```

Firefox and Chrome on Linux may need the certificate imported in their own settings.

## Reinstalls

Uninstalling deletes the CA. After a reinstall, remove the old certificate from each device and trust the new one.
