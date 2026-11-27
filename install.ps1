[CmdletBinding()]
param(
    [ValidateSet('both','codex','claude')] [string]$Target = 'both',
    [string]$From = $PSScriptRoot,
    [switch]$DryRun,
    [switch]$Uninstall,
    # Background tidying model (written to the Miaomory config after install). A non-Claude name such as GLM-5.3-Flash
    # implies -ClaudeGateway: the tidier then uses the model gateway configured in the user's Claude Code.
    [string]$ClaudeModel = '',
    [switch]$ClaudeGateway,
    # Codex tidying model; when ~/.codex/config.toml sets a custom model_provider, the tidier uses it too.
    [string]$CodexModel = ''
)
$ErrorActionPreference = 'Stop'
$market = Join-Path $env:LOCALAPPDATA 'Miaomory\marketplace'
function Invoke-Checked([string]$Program, [string[]]$Arguments) {
    Write-Host "$Program $($Arguments -join ' ')"
    if ($DryRun) { return }
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program exited with $LASTEXITCODE" }
}
function Get-Client([string]$Name) {
    foreach ($suffix in '.exe', '.cmd') {
        $cmd = Get-Command "$Name$suffix" -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($cmd) { return $cmd.Source }
    }
    throw "$Name is required."
}
if (!$Uninstall) {
    $source = (Resolve-Path -LiteralPath $From).Path
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    $pythonArgs = @()
    if ($launcher) { $pythonArgs += '-3' } else { $launcher = Get-Command python.exe }
    $pythonArgs += @('-X','utf8')
    Invoke-Checked $launcher.Source ($pythonArgs + @('-c','import sys; sys.exit(sys.version_info < (3, 9))'))
}
foreach ($hostName in 'codex','claude') {
    if ($Target -ne 'both' -and $Target -ne $hostName) { continue }
    $client = Get-Client $hostName
    if ($Uninstall) {
        if ($hostName -eq 'codex') { Invoke-Checked $client @('plugin','remove','miaomory@miaomory-local') }
        else { Invoke-Checked $client @('plugin','uninstall','miaomory@miaomory') }
        continue
    }
    if ($hostName -eq 'codex') {
        $scriptName = 'build_plugin.py'
        $manifestDir = '.agents\plugins'
    } else {
        $scriptName = 'build_claude_plugin.py'
        $manifestDir = '.claude-plugin'
    }
    $out = Join-Path $market "dist\$hostName-plugin"
    $manifest = Join-Path $manifestDir 'marketplace.json'
    if (!(Test-Path -LiteralPath (Join-Path $source $manifest) -PathType Leaf)) { throw "Missing $manifest" }
    if (!$DryRun) {
        [void][IO.Directory]::CreateDirectory((Join-Path $market $manifestDir))
        Copy-Item -LiteralPath (Join-Path $source $manifest) -Destination (Join-Path $market $manifest)
    }
    Invoke-Checked $launcher.Source ($pythonArgs + @((Join-Path $source "scripts\$scriptName"),'--out',$out))
    if ($hostName -eq 'codex') {
        Invoke-Checked $client @('plugin','marketplace','add',$market)
        Invoke-Checked $client @('plugin','add','miaomory@miaomory-local')
    } else {
        Invoke-Checked $client @('plugin','install','miaomory','--marketplace',$market)
    }
    $priorPath = $env:PYTHONPATH
    try {
        $env:PYTHONPATH = Join-Path $out 'lib'
        $module = if ($hostName -eq 'codex') { 'miaomory_codex' } else { 'miaomory_claude' }
        function Set-MiaomoryConfig([string]$Key, [string]$Value) {
            Invoke-Checked $launcher.Source ($pythonArgs + @('-m', $module, 'config', $Key, $Value))
        }
        if ($hostName -eq 'claude') {
            $gateway = $ClaudeGateway -or ($ClaudeModel -and $ClaudeModel -notmatch '^(haiku|sonnet|opus|fable|claude-.+)$')
            if ($gateway) {
                Set-MiaomoryConfig 'claude.load_user_settings' 'true'
                Set-MiaomoryConfig 'claude.auth_env' 'inherit'
                Set-MiaomoryConfig 'claude.fallback' '[]'
            }
            if ($ClaudeModel) { Set-MiaomoryConfig 'claude.model' $ClaudeModel }
        } elseif ($CodexModel) {
            $codexHome = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $env:USERPROFILE '.codex' }
            $toml = Join-Path $codexHome 'config.toml'
            if ((Test-Path -LiteralPath $toml) -and
                (Select-String -LiteralPath $toml -Pattern '^\s*model_provider\s*=' -Quiet) -and
                -not (Select-String -LiteralPath $toml -Pattern '^\s*model_provider\s*=\s*"?openai' -Quiet)) {
                Set-MiaomoryConfig 'codex.ignore_user_config' 'false'
            }
            Set-MiaomoryConfig 'model.name' $CodexModel
        }
    } finally {
        $env:PYTHONPATH = $priorPath
    }
}

