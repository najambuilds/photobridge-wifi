# Security

PhotoBridge Wifi runs a small web server on your PC so your iPhone can reach it on your home network.

## How it is protected
- The iPhone needs a secret link (a random token in the QR code). Without it, requests are refused.
- The PC dashboard (`/desk` and `/pc/...`) only answers requests from the PC itself.
- You can make a new secret link (Settings → New secret link) and block devices (Settings → Devices).
- Nothing is sent to the internet.

## Tips
- Use it on your home or office Wi‑Fi, not on public Wi‑Fi.
- If someone else got your link, press **New secret link**.

## Reporting a problem
Please email **najamulsaqibawan@gmail.com** with the details instead of opening a public issue. I will reply as soon as I can.
