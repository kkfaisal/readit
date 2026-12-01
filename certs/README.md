# Extra root certificates

Only needed on networks that inspect HTTPS traffic (for example **Zscaler**, Netskope or a company
proxy). On those networks, calls from the containers to OpenAI, Anthropic or DeepSeek fail with
"blocked by a certificate readIT does not trust".

Put your company's root certificate here in **PEM** format (`.crt`, `.pem` or `.cer`, text starting with
`-----BEGIN CERTIFICATE-----`), then restart: `docker compose restart api worker`.

Files in this folder are ignored by git (except this README), because they belong to your network.

## Getting the certificate

**macOS** (example for Zscaler):

```bash
security find-certificate -a -c "Zscaler Root CA" -p /Library/Keychains/System.keychain > certs/zscaler-root.crt
```

**Windows**: open `certmgr.msc` → Trusted Root Certification Authorities → Certificates, right-click
your company root → All Tasks → Export → "Base-64 encoded X.509 (.CER)".

**Linux**: ask your IT team, or look in `/usr/local/share/ca-certificates/`.
