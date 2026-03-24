# Black Shark OTA API Reference

Reverse-engineered from `OTA.apk` (`com.blackshark.ota`) extracted from the stock Klein
ROM at `system/priv-app/OTA/OTA.apk`. Decompiled with androguard. All authentication
parameters, encryption keys, and signing algorithms are hardcoded in the APK.

## Endpoints

| Endpoint | Protocol | Use Case | Status (2026-03) |
|----------|----------|----------|------------------|
| `https://ota-api.blackshark.com/upgrade_check/` | HTTPS | CN + Global check | Working (CN) |
| `http://otaapi.blackshark.com:50054/V1/Ota/Check/` | HTTP | Legacy CN check | HTTP 500 |
| `https://gl-ota-api.blackshark.com/upgrade_check/` | HTTPS | Global check | Empty response |
| `https://test-ota-api.blackshark.com/upgrade_check/` | HTTPS | CN test/staging | Unknown |
| `https://gl-test-ota-api.blackshark.com/upgrade_check/` | HTTPS | Global test/staging | Unknown |
| `https://oversea-otaapi.blackshark.com:443/V1/Ota/Check/` | HTTPS | Legacy overseas | Unknown |

The working endpoint for CN queries is `https://ota-api.blackshark.com/upgrade_check/`.
Global (KLE-H0) returns error 208 "产品不存在" (product doesn't exist) on all endpoints.

### Endpoint Selection Logic (from `OtaPropertie.getOTAServerAddress`)

```
isOversea = ZSFeature.ZEUSIS_FEATURE_OVERSEA (system property)
isOldProduct = ro.build.product in ["shark", "bullhead", "skywalker", "darklighter"]
beta.state = persist.vendor.phone.beta.state (0=default, 1=beta, 2=commercial, 3=money)

if !isOversea:
    if isOldProduct:
        beta=1 → resource 2131361824 (CN old beta)
        beta=2 → resource 2131361820 (CN old commercial)
        default → resource 2131361823
    else:
        beta=1 → resource 2131361823 (CN new beta)
        beta=2 → resource 2131361819 (CN new commercial)
        default → resource 2131361823
else:
    if isOldProduct:
        beta=1 → resource 2131361826 (global old beta)
        beta=2 → resource 2131361822 (global old commercial)
        default → resource 2131361825
    else:
        beta=1 → resource 2131361825 (global new beta)
        beta=2 → resource 2131361821 (global new commercial)
        default → resource 2131361825
```

Resource IDs map to string URLs in `resources.arsc`. Klein (codename "klein") is NOT
an old product, so it uses the "new" code paths.

## Authentication

All requests use the same authentication scheme regardless of endpoint.

### Request Signing

```
Sign = SHA1("AppID" + APP_ID + "AppKey" + APP_KEY + "Body" + json_body + "Timestamp" + timestamp)
```

Constants (hardcoded in `OtaConstant`):
- `APP_ID` = `"3030005071"`
- `APP_KEY` = `"9876543210"`
- `timestamp` = current time in milliseconds (e.g., `"1772798188051"`)
- `json_body` = compact JSON string of the request body (no whitespace)

The SHA1 is computed over the **literal concatenation** of the label-value pairs.
For example:
```
SHA1("AppID3030005071AppKey9876543210Body{\"DeviceId\":\"...\"}Timestamp1772798188051")
```

### IMEI Encryption (`EncryptUtils.getBsEncryptString`)

The DeviceId field contains an AES-encrypted IMEI:

```
key = MD5(APP_ID + Build.MODEL)[8:24]     // 16 hex chars = 128-bit AES key
iv  = key[0:16]                            // IV = first 16 bytes of key string
ciphertext = AES_CBC_PKCS5(IMEI, key, iv)
DeviceId = Base64_NO_WRAP(ciphertext)
```

Where:
- `APP_ID` = `"3030005071"`
- `Build.MODEL` = `"SHARK KLE-A0"` (CN) or `"SHARK KLE-H0"` (Global)
- `MD5()` returns lowercase hex string, `[8:24]` extracts chars 8-23 (16 chars)
- AES mode: CBC with PKCS5Padding
- Base64 flag 2 = NO_WRAP (no line breaks)

Example for CN Klein:
```
MD5("3030005071SHARK KLE-A0") = "????????ee545ac32596073c????????"
key = "ee545ac32596073c"
```

### Old Product Path

For old products (shark, bullhead, skywalker, darklighter), the request body differs:
- Non-beta, non-overseas: uses `"IMEI"` field with plain IMEI (no encryption)
- Beta: uses `"DeviceId"` with encrypted IMEI (same as new products)
- Overseas: uses `"IMEI"` with `getOverSeaIMEI()` transformation

Klein is NOT an old product, so it always uses the encrypted `DeviceId` path.

## Request Format

### HTTP Headers

```
Content-Type: application/x-javascript
AppID: 3030005071
Model: SHARK KLE-A0                 // Build.MODEL (device hardware model)
Timestamp: 1772798188051            // milliseconds since epoch
Sign: 7094ebe96faea26880b73901...   // SHA1 hex (40 chars)
Content-Length: 142                  // byte length of JSON body
Connection: close
```

### Request Body (JSON)

For new products (Klein, etc.):

```json
{
  "DeviceId": "z822rELwEYyuWWDbb8kPLQ==",
  "RegID": "",
  "Channel": "00",
  "Carrier": "00",
  "Model": "KLE-A0",
  "Version": "KLEN2011100CN00MQ3",
  "Special": 0
}
```

| Field | Source | Description |
|-------|--------|-------------|
| `DeviceId` | `EncryptUtils.getBsEncryptString(IMEI, APP_ID)` | AES-encrypted IMEI (see above) |
| `RegID` | `SharedPreferences("have_push_register_id")` | Push notification registration ID (empty string if unregistered) |
| `Channel` | `OemInfoUtil.getChannel()` | Country code from OEM info. Returns "KR" or "JP" if matching; "00" otherwise |
| `Carrier` | `getSoftwareVersion()[-5] + [-4]` | 2-char carrier code from software version string. For "KLEN2011100CN00MQ3": chars at index [-5]='0', [-4]='0' → "00" |
| `Model` | `Build.PRODUCT` (`ro.product.name`) | Product name: "KLE-A0" (CN), "KLE-H0" (Global) |
| `Version` | `ro.build.bs_id` or `ro.build.id` | Current firmware build ID |
| `Special` | `isInstalledGMS()` | 1 if Google Play Services installed, 0 otherwise |

### Field Derivation Details

**Channel** (`OemInfoUtil.getChannel`):
Reads the "country" element from the "CUSTOMIZATION" block via `com.blackshark.oeminfo.OemInfo`
(a system-level service). Matches against `["KR", "JP"]` for new products or
`["KR", "TW", "JP"]` for old products. Returns the matched country code or "00" if no match.

**Carrier** (`OtaUtil.getCarrier`):
```java
String version = getSoftwareVersion();  // e.g., "KLEN2011100CN00MQ3"
char[] chars = version.toCharArray();
int len = chars.length;                 // 18
carrier = chars[len-5] + chars[len-4];  // chars[13]='0' + chars[14]='0' → "00"
```

For CN versions like "KLEN2011100**CN00**MQ3", the carrier is always "00".

**Model** (`OtaUtil.getProductNameRoot`):
Simply returns `Build.PRODUCT` unchanged (the `isRoot()` check has no effect on the return value).

**Special** (`OtaUtil.isInstalledGMS`):
Iterates installed packages looking for `com.google.android.gms` or `com.google.android.gsf`.
Returns 1 if found, 0 if not. CN devices without Google Play return 0.

## Response Format

### Success Response (Code 0)

```json
{
  "Code": 0,
  "Message": "SUCCESS",
  "Data": {
    "NewestVersion": "KLEN2211210CN00MR6",
    "IsForceUpdate": true,
    "Size": 2865369642,
    "Packages": [
      {
        "FingerPrint": "",
        "Description": "更新 谷歌安全补丁\n优化 系统稳定性",
        "Type": 1,
        "MobileNetworkDownload": 0,
        "SrcVersion": "KLEN2011100CN00MQ3",
        "Carrier": "00",
        "Channel": "00",
        "Model": "KLE-A0",
        "Version": "KLEN2101290CN00MQ4",
        "URL": "http://cdn-ota.blackshark.com/KLE-A0/20210205...-klein-deltaota_....zip",
        "Validation": "a4c747548dd88a422dc4cf8c80230edf",
        "Size": 132456273,
        "SpecialNote": "",
        "LogSwitch": 0
      }
    ]
  }
}
```

| Response Field | Type | Description |
|----------------|------|-------------|
| `Code` | int | 0 = success, see error codes below |
| `Message` | string | Human-readable status |
| `Data.NewestVersion` | string | Latest available build ID |
| `Data.IsForceUpdate` | bool | Whether update is mandatory |
| `Data.Size` | long | Total bytes across all packages |
| `Data.Packages` | array | Ordered list of delta OTAs forming a chain |

| Package Field | Type | Description |
|---------------|------|-------------|
| `SrcVersion` | string | Source/base firmware version for this delta |
| `Version` | string | Target firmware version after applying delta |
| `URL` | string | CDN download URL (`http://cdn-ota.blackshark.com/...`) |
| `Validation` | string | MD5 hash of the zip file |
| `Size` | long | File size in bytes |
| `Description` | string | Changelog text (Chinese for CN builds) |
| `Type` | int | Update type (1 = delta OTA) |
| `MobileNetworkDownload` | int | 0 = WiFi only, 1 = allow mobile data |
| `FingerPrint` | string | Build fingerprint (usually empty) |
| `SpecialNote` | string | Additional notes (usually empty) |
| `LogSwitch` | int | Debug logging toggle |

The `Packages` array contains the **complete delta chain** from the queried version to
the latest version. Each package's `SrcVersion` matches the previous package's `Version`,
forming a sequential chain. The client matches its current version to the `SrcVersion`
of the first package and applies deltas in order.

### Error Codes

| Code | Message | Description |
|------|---------|-------------|
| 0 | SUCCESS | Update available, packages in Data |
| 100 | 版本无须更新 | Already on latest version |
| 208 | 产品不存在 | Product/model not found in database |
| 602 | 参数缺失或类型不匹配 | Missing required fields or wrong types |

HTTP 500 with empty body occurs when the server fails to process the request internally
(e.g., invalid encrypted DeviceId that can't be decrypted).

## CDN URL Pattern

```
http://cdn-ota.blackshark.com/{MODEL}/{TIMESTAMP}-{CODENAME}-deltaota_{HASH}.zip
```

Where:
- `{MODEL}` = product name (e.g., "KLE-A0")
- `{TIMESTAMP}` = build timestamp "YYYYMMDDHHmmss"
- `{CODENAME}` = device codename (e.g., "klein")
- `{HASH}` = MD5 hash of the file (matches `Validation` field)

Some newer URLs use a different pattern:
```
http://cdn-ota.blackshark.com/{MODEL}/{TIMESTAMP}-{CODENAME}-deltaota_{DATE1}_{DATE2}_{HASH_PREFIX}.zip
```

## Python Implementation

```python
#!/usr/bin/env python3
"""Query the Black Shark OTA API for firmware updates."""

import hashlib, json, time, base64, urllib.request
from Crypto.Cipher import AES  # pip install pycryptodome

APP_ID  = "3030005071"
APP_KEY = "9876543210"
API_URL = "https://ota-api.blackshark.com/upgrade_check/"

# Device parameters
DEVICES = {
    "CN":     {"model": "KLE-A0", "build_model": "SHARK KLE-A0"},
    "Global": {"model": "KLE-H0", "build_model": "SHARK KLE-H0"},
}

def md5_hex(s: str) -> str:
    return hashlib.md5(s.encode()).hexdigest()

def sha1_hex(s: str) -> str:
    return hashlib.sha1(s.encode()).hexdigest()

def encrypt_imei(imei: str, build_model: str) -> str:
    """AES/CBC/PKCS5 encrypt IMEI, return base64."""
    key_str = md5_hex(APP_ID + build_model)[8:24]
    key = key_str.encode()
    iv = key_str[:16].encode()
    plaintext = imei.encode()
    pad_len = 16 - (len(plaintext) % 16)
    padded = plaintext + bytes([pad_len] * pad_len)
    cipher = AES.new(key, AES.MODE_CBC, iv)
    return base64.b64encode(cipher.encrypt(padded)).decode()

def query_ota(version: str, variant: str = "CN",
              imei: str = "864297040000003") -> dict:
    """Query OTA API for updates from a given version."""
    dev = DEVICES[variant]
    device_id = encrypt_imei(imei, dev["build_model"])

    body = {
        "DeviceId": device_id,
        "RegID":    "",
        "Channel":  "00",
        "Carrier":  "00",
        "Model":    dev["model"],
        "Version":  version,
        "Special":  0,
    }
    body_json = json.dumps(body, separators=(",", ":"))

    timestamp = str(int(time.time() * 1000))
    sign_input = (f"AppID{APP_ID}AppKey{APP_KEY}"
                  f"Body{body_json}Timestamp{timestamp}")
    sign = sha1_hex(sign_input)

    headers = {
        "Content-Type": "application/x-javascript",
        "AppID":        APP_ID,
        "Model":        dev["build_model"],
        "Timestamp":    timestamp,
        "Sign":         sign,
    }

    req = urllib.request.Request(
        API_URL, data=body_json.encode(),
        headers=headers, method="POST"
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode())

if __name__ == "__main__":
    import sys
    version = sys.argv[1] if len(sys.argv) > 1 else "KLEN2011100CN00MQ3"
    result = query_ota(version)
    if result["Code"] == 0:
        packages = result["Data"]["Packages"]
        newest = result["Data"]["NewestVersion"]
        print(f"Newest: {newest} ({len(packages)} delta packages)")
        for p in packages:
            size_mb = p["Size"] / (1024 * 1024)
            print(f"  {p['SrcVersion']} -> {p['Version']}  "
                  f"({size_mb:.0f} MB)  MD5:{p['Validation']}")
            print(f"    {p['URL']}")
    else:
        print(f"Error {result['Code']}: {result['Message']}")
```

Usage:
```bash
pip install pycryptodome
python3 blackshark-ota-query.py KLEN2005120CN00MP4   # from first version
python3 blackshark-ota-query.py KLEN2211210CN00MR6   # check if latest
```

## Known Product Models

| Model | Build.MODEL | Build.PRODUCT | ro.build.product | isOldProduct |
|-------|-------------|---------------|------------------|--------------|
| Black Shark 3 CN | SHARK KLE-A0 | KLE-A0 | klein | false |
| Black Shark 3 Global | SHARK KLE-H0 | KLE-H0 | klein | false |
| Black Shark (1st gen) | ? | shark | shark | true |

Old products: shark, bullhead, skywalker, darklighter — use different request format.

## Source APK

- **Path**: `system/priv-app/OTA/OTA.apk` (stock ROM)
- **Package**: `com.blackshark.ota`
- **Key classes**:
  - `com.blackshark.deviceinfosdk.EncryptUtils` — AES encryption/decryption, MD5, SHA1
  - `com.blackshark.ota.net.HttpPostReqUtil` — HTTP POST with signing (post, report)
  - `com.blackshark.ota.net.OtaHttpUtils` — Response parsing
  - `com.blackshark.ota.service.OtaService` — Request body construction
  - `com.blackshark.ota.util.OtaUtil` — Device info helpers (IMEI, version, carrier, channel)
  - `com.blackshark.ota.util.OtaPropertie` — Server URL selection, device state
  - `com.blackshark.ota.util.OtaDeviceUtil` — IMEI retrieval from TelephonyManager
  - `com.blackshark.ota.util.OemInfoUtil` — OEM customization (country/channel)
  - `com.blackshark.ota.entity.OtaPackageEntity` — Download URL, version, MD5, size
  - `com.blackshark.ota.entity.OtaResponseEntity` — Parsed API response
  - `com.blackshark.ota.entity.OtaRequestEntity` — Request parameters (hw, swv, imei)
- **Decompilation tool**: `androguard` (`pip install androguard`)
- **Encryption dependency**: `pycryptodome` (`pip install pycryptodome`)
