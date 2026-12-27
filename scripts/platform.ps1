<#
.SYNOPSIS
  Start, use and remove the platform and its demo. Run without arguments for help.
#>
param(
    [Parameter(Position = 0)][string]$Command = 'help',
    [Parameter(Position = 1, ValueFromRemainingArguments = $true)][string[]]$Rest = @()
)
$ErrorActionPreference = 'Stop'
$env:BUILDX_NO_DEFAULT_ATTESTATIONS = '1' # Unchanged builds keep their digest, so containers are not recreated.
$root = Split-Path -Parent $PSScriptRoot
$cluster = 'infra-demo'
$kubeconfig = '.demo/kubeconfig'
$apps = 'llm', 'video', 'shop'
$scenarios = 'baseline', 'latency', 'cpu', 'memory', 'errors', 'queue', 'degraded', 'replicas'

function Show-Usage {
    @'
Usage: scripts\platform.ps1 <command>

  init                 Create .env with random secrets (does nothing when it exists)
  up                   Build and start the platform
  demo [--logs]        Start the platform and the Compose demo; --logs adds Elasticsearch (about 1 GB of memory)
  kind                 Start the platform and create the Kubernetes test cluster with Prometheus
  deploy <app>         Deploy a test app in that cluster and connect it: llm, video or shop
  remove <app>         Remove the app from the cluster; its scans stay in the dashboard
  scenario <name> [compose|llm|video|shop]
                       Compose demo: baseline, latency, cpu, memory, errors, queue, degraded or replicas
                       Test apps: baseline or load
  scan [minutes] [compose|llm|video|shop]
                       Scan and wait for the result (default: 5 minutes, compose)
  report               Print the newest report as Markdown
  status               Show the containers
  stop                 Stop the containers and keep all data
  clean [--yes]        Remove the containers, volumes and kind cluster of this project
'@
}

function Assert-Success([string]$What) { if ($LASTEXITCODE -ne 0) { throw "$What failed (exit code $LASTEXITCODE)." } }
function Assert-Tool([string]$Name) {
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) { throw "$Name is required. See docs/setup.md." }
}
function Get-Argument([int]$Index, [string]$Default) { if ($Rest.Count -gt $Index) { $Rest[$Index] } else { $Default } }

function Get-KindPath {
    if (Get-Command kind -ErrorAction SilentlyContinue) { return 'kind' }
    $local = Join-Path $root '.tools\bin\kind.exe'
    if (Test-Path $local) { return $local }
    throw 'kind is required for this command. See docs/setup.md.'
}

function Test-Cluster { [bool](docker ps -q --filter "name=^$cluster-control-plane`$") }

function Get-ClusterNodes([switch]$All) {
    $options = @('-q'); if ($All) { $options = @('-aq') }
    docker ps @options --filter "label=io.x-k8s.kind.cluster=$cluster"
}

function Get-ComposeArguments {
    $result = 'compose', '--project-directory', '.', '-f', 'compose.yaml'
    if (Test-Cluster) { $result += '-f', 'deploy/compose/compose.kind.yaml' }
    $result
}

function Invoke-Compose([string[]]$Arguments) {
    $all = @(Get-ComposeArguments) + $Arguments
    $ErrorActionPreference = 'Continue' # Windows PowerShell treats redirected progress output as errors.
    & docker @all
    Assert-Success "docker compose $($Arguments -join ' ')"
}

function Invoke-Client([string[]]$Arguments) { Invoke-Compose (@('--progress', 'quiet', 'run', '--rm', '--no-deps', '-T', 'cli') + $Arguments) }

function Invoke-Kind([string[]]$Arguments) {
    $kind = Get-KindPath
    $ErrorActionPreference = 'Continue'
    & $kind @Arguments
    Assert-Success "kind $($Arguments[0]) $($Arguments[1])"
}

function Invoke-Kube([string[]]$Arguments) {
    $ErrorActionPreference = 'Continue'
    & kubectl --kubeconfig $kubeconfig @Arguments
    Assert-Success "kubectl $($Arguments[0])"
}

function Write-Text([string]$Path, [string]$Text) {
    [IO.File]::WriteAllText((Join-Path $root $Path), $Text, (New-Object Text.UTF8Encoding $false))
}

function Initialize-Environment {
    if (Test-Path .env) { Write-Host '.env exists and was not changed.'; return }
    $random = [Security.Cryptography.RandomNumberGenerator]::Create()
    $key = New-Object byte[] 32; $random.GetBytes($key)
    $password = New-Object byte[] 24; $random.GetBytes($password)
    $keyText = [Convert]::ToBase64String($key).Replace('+', '-').Replace('/', '_')
    $passwordText = -join ($password | ForEach-Object { $_.ToString('x2') })
    $text = [IO.File]::ReadAllText((Join-Path $root '.env.example'))
    $text = $text -replace '(?m)^APP_SECRET_KEY=.*?$', "APP_SECRET_KEY=$keyText" -replace '(?m)^POSTGRES_PASSWORD=.*?$', "POSTGRES_PASSWORD=$passwordText"
    Write-Text '.env' ($text.Replace("`r", ''))
    Write-Host 'Created .env with new secrets.'
}

function Get-Port([string]$Name, [string]$Default) {
    $line = Get-Content .env | Where-Object { $_ -match "^$Name=(.+)" } | Select-Object -Last 1
    if ($line) { $line.Substring($Name.Length + 1).Trim() } else { $Default }
}

function Start-Platform {
    Assert-Tool docker
    Initialize-Environment
    Invoke-Compose 'up', '-d', '--build', '--wait', '--wait-timeout', '180', 'backend', 'worker', 'frontend'
    Write-Host "Dashboard: http://localhost:$(Get-Port DASHBOARD_PORT 3080)"
}

function Start-Demo {
    Start-Platform
    $register = @('register-compose')
    if ($Rest -contains '--logs') {
        $register += '--logs'
        $env:DEMO_ELASTICSEARCH_URL = 'http://elasticsearch:9200'
        Invoke-Compose '--profile', 'logs', 'up', '-d', '--wait', '--wait-timeout', '240', 'elasticsearch'
        Invoke-Client 'init-logs'
    }
    Invoke-Compose '--profile', 'demo', 'up', '-d', '--build', '--wait', '--wait-timeout', '180'
    Invoke-Client $register
    Write-Host "Prometheus: http://localhost:$(Get-Port PROMETHEUS_PORT 9190)  Grafana: http://localhost:$(Get-Port GRAFANA_PORT 3180)"
}

function Start-KindCluster {
    Assert-Tool docker; Assert-Tool kubectl
    Initialize-Environment
    Get-KindPath | Out-Null
    New-Item -ItemType Directory -Force .demo | Out-Null
    if (-not (docker ps -aq --filter "name=^$cluster-control-plane`$")) {
        # A separate kubeconfig, so that your own current context stays as it is.
        Invoke-Kind 'create', 'cluster', '--config', 'deploy/kubernetes/kind-cluster.yaml', '--kubeconfig', $kubeconfig, '--wait', '180s'
    }
    elseif (-not (Test-Cluster)) {
        docker start @(Get-ClusterNodes -All) | Out-Null
        Assert-Success 'docker start'
        Invoke-Kube 'wait', '--for=condition=Ready', 'node', '--all', '--timeout=180s'
    }
    Invoke-Kind 'export', 'kubeconfig', '--name', $cluster, '--kubeconfig', $kubeconfig
    if (-not (Invoke-Kube 'get', 'nodes', '-l', 'pool=llm', '-o', 'name')) {
        throw "This kind cluster comes from an older version of the demo. Remove it with: kind delete cluster --name $cluster"
    }
    Invoke-Kube 'apply', '-f', 'deploy/kubernetes/monitoring.yaml'
    Invoke-Kube '-n', 'monitoring', 'wait', '--for=condition=Available', 'deployment', '--all', '--timeout=300s'
    Start-Platform
    Invoke-Kube 'get', 'nodes'
    Write-Host "The nodes are containers named $cluster-*. Next: scripts\platform.ps1 deploy llm, video or shop"
}

function Assert-App([string]$App) { if ($apps -notcontains $App) { throw "Choose an app: $($apps -join ', ')" } }

function Start-App {
    $app = Get-Argument 0 ''
    Assert-App $app
    if (-not (Test-Cluster) -or -not (Invoke-Kube 'get', 'namespace', 'monitoring', '--ignore-not-found', '-o', 'name')) { Start-KindCluster }
    docker build -q --provenance=false -t infra-intelligence/demo-apps:1.0.0 demo/apps | Out-Null
    Assert-Success 'docker build'
    Invoke-Kind 'load', 'docker-image', 'infra-intelligence/demo-apps:1.0.0', '--name', $cluster
    if ($app -eq 'llm') {
        Write-Host 'Building the language model image. The first time, this downloads about 1.7 GB.'
        docker build -q --provenance=false -t infra-intelligence/demo-llm:1.0.0 demo/llm | Out-Null
        Assert-Success 'docker build'
        $node = Invoke-Kube 'get', 'nodes', '-l', 'pool=llm', '-o', 'jsonpath={.items[*].metadata.name}'
        Invoke-Kind 'load', 'docker-image', 'infra-intelligence/demo-llm:1.0.0', '--name', $cluster, '--nodes', $node
    }
    $existed = Invoke-Kube 'get', 'namespace', "demo-$app", '--ignore-not-found', '-o', 'name'
    Invoke-Kube 'apply', '-f', "deploy/kubernetes/apps/$app.yaml"
    # The image keeps its tag, so running pods would not notice a new build.
    if ($existed) { Invoke-Kube '-n', "demo-$app", 'rollout', 'restart', 'deployment' }
    foreach ($deployment in (Invoke-Kube '-n', "demo-$app", 'get', 'deployment', '-o', 'name')) {
        Invoke-Kube '-n', "demo-$app", 'rollout', 'status', $deployment, '--timeout=300s'
    }
    $token = (Invoke-Kube '-n', 'monitoring', 'create', 'token', 'infra-intelligence-reader', '--duration=168h').Trim()
    $encoded = Invoke-Kube 'config', 'view', '--raw', '--minify', '-o', 'jsonpath={.clusters[0].cluster.certificate-authority-data}'
    $ca = [Text.Encoding]::ASCII.GetString([Convert]::FromBase64String($encoded))
    $json = @{ token = $token; ca = $ca } | ConvertTo-Json -Compress
    $arguments = @(Get-ComposeArguments) + '--progress', 'quiet', 'run', '--rm', '--no-deps', '-T', 'cli', 'register-app', $app
    $ErrorActionPreference = 'Continue'
    $json | & docker @arguments
    Assert-Success 'Connecting the app'
    Invoke-Kube '-n', "demo-$app", 'get', 'pods', '-o', 'wide'
    Write-Host "Wait a few minutes, then scan: scripts\platform.ps1 scan 5 $app"
    Write-Host 'The access token is valid for 7 days. Run this command again to renew it.'
}

function Remove-App {
    $app = Get-Argument 0 ''
    Assert-App $app
    Invoke-Kube 'delete', 'namespace', "demo-$app", '--ignore-not-found'
    Write-Host "Removed $app from the cluster. Its scans are still in the dashboard."
}

function Set-AppScenario([string]$Name, [string]$App) {
    Assert-App $App
    if ('baseline', 'load' -notcontains $Name) { throw 'Test apps have the scenarios baseline and load.' }
    $users = @{ llm = 'llm-users'; video = 'video-players'; shop = 'shoppers' }[$App]
    $pod = Invoke-Kube '-n', "demo-$App", 'get', 'pods', '-l', "app=$users", '--field-selector=status.phase=Running', '-o', 'jsonpath={.items[0].metadata.name}'
    $code = "import urllib.request as u; print(u.urlopen(u.Request('http://127.0.0.1:8080/scenario?name=$Name', method='POST'), timeout=30).read().decode())"
    Invoke-Kube '-n', "demo-$App", 'exec', $pod, '--', 'python', '-c', $code
}

function Set-Scenario {
    $name = Get-Argument 0 ''
    $target = Get-Argument 1 'compose'
    if ($target -ne 'compose') { Set-AppScenario $name $target; return }
    if ($scenarios -notcontains $name) { throw "Choose a scenario: $($scenarios -join ', ')" }
    if ($name -eq 'replicas') {
        Invoke-Client 'scenario', 'baseline'
        Invoke-Compose '--profile', 'demo', 'stop', 'inference-engine-2'
        Write-Host 'One of two inference instances is stopped. Use the scenario "baseline" to restore it.'
    }
    else {
        Invoke-Compose '--profile', 'demo', 'up', '-d', '--no-recreate', '--wait', 'inference-engine-2'
        Invoke-Client 'scenario', $name
    }
}

function Stop-Platform {
    Invoke-Compose '--profile', 'demo', '--profile', 'logs', 'stop'
    if (Test-Cluster) { docker stop @(Get-ClusterNodes) | Out-Null }
}

function Remove-Platform {
    if ($Rest -notcontains '--yes') {
        $answer = Read-Host "This deletes the platform's containers, its database with all scans, and the kind cluster '$cluster'. Continue? [y/N]"
        if ($answer -notmatch '^[yY]$') { Write-Host 'Nothing was removed.'; return }
    }
    if (-not (Test-Path .env)) { Initialize-Environment }
    Invoke-Compose '--profile', 'demo', '--profile', 'logs', '--profile', 'tools', 'down', '--volumes', '--remove-orphans'
    if (docker ps -aq --filter "name=^$cluster-control-plane`$") {
        Invoke-Kind 'delete', 'cluster', '--name', $cluster, '--kubeconfig', $kubeconfig
    }
    if (Test-Path $kubeconfig) { Remove-Item $kubeconfig }
    Write-Host 'Removed. Your .env and the built images are kept.'
}

Push-Location $root
try {
    switch ($Command) {
        'init' { Initialize-Environment }
        'up' { Start-Platform }
        'demo' { Start-Demo }
        'kind' { Start-KindCluster }
        'deploy' { Start-App }
        'remove' { Remove-App }
        'scenario' { Set-Scenario }
        'scan' { Invoke-Client 'scan', '--minutes', (Get-Argument 0 '5'), '--target', (Get-Argument 1 'compose') }
        'report' { Invoke-Client 'report' }
        'status' { Invoke-Compose '--profile', 'demo', '--profile', 'logs', 'ps', '--all' }
        'stop' { Stop-Platform }
        'clean' { Remove-Platform }
        default { Show-Usage }
    }
}
finally { Pop-Location }
