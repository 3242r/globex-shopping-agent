$ErrorActionPreference='Stop'
$project=Split-Path -Parent $PSScriptRoot
$file=Join-Path $project '.env'
if(Test-Path -LiteralPath $file) { Write-Output '.env already exists; preserved.'; exit 0 }
function New-LocalSecret {
    $bytes=New-Object byte[] 32
    $rng=[Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    return ([BitConverter]::ToString($bytes)).Replace('-','').ToLowerInvariant()
}
$lines=@(
    'GLOBEX_DB_PASSWORD='+(New-LocalSecret)
    'GLOBEX_ROOT_PASSWORD='+(New-LocalSecret)
    'GLOBEX_ADMIN_TOKEN='+(New-LocalSecret)
    'GLOBEX_ALICE_TOKEN='+(New-LocalSecret)
    'GLOBEX_BOB_TOKEN='+(New-LocalSecret)
    'GLOBEX_EVENT_TRANSPORT=local'
    'GLOBEX_DEMO_PAYMENTS_ENABLED=true'
)
[IO.File]::WriteAllLines($file,$lines,[Text.UTF8Encoding]::new($false))
Write-Output 'Created project-local .env with random development credentials. Do not commit it.'
