$ErrorActionPreference = 'SilentlyContinue'
try {
  $r = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:18830/health' -TimeoutSec 3
  if ($r.StatusCode -eq 200) { exit 0 }
} catch {}
Start-Process -FilePath 'C:\Program Files\Python312\pythonw.exe' -ArgumentList '<home>\bin\workbuddy_bridge\bridge.py' -WindowStyle Hidden
