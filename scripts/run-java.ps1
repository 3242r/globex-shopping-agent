param([switch]$RocketMQ)
$ErrorActionPreference='Stop'
$project=Join-Path (Split-Path -Parent $PSScriptRoot) 'commerce'
Push-Location $project
try {
    if(-not (Test-Path -LiteralPath '.env')) { throw 'Run python scripts/setup.py from repository root first.' }
    foreach($line in [IO.File]::ReadAllLines((Join-Path $project '.env'))) {
        if($line -match '^([A-Z_]+)=(.*)$') { [Environment]::SetEnvironmentVariable($Matches[1],$Matches[2],'Process') }
    }
    if($RocketMQ) {
        docker compose --profile rocketmq up -d --wait
        $env:GLOBEX_EVENT_TRANSPORT='rocketmq'
    } else { docker compose up -d --wait mysql redis }
    if($LASTEXITCODE -ne 0) { throw 'Container startup failed' }
    mvn -s build-settings.xml -B -ntp package '-DskipTests'
    if($LASTEXITCODE -ne 0) { throw 'Build failed' }
    java '-Xms128m' '-Xmx384m' '-XX:ActiveProcessorCount=4' -jar target/globex-java-commerce-0.1.0.jar
} finally { Pop-Location }
