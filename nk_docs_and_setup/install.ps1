# NK Hub 1-Click Automated Installer per Windows (Core ABI: 1.0.0-Generation)
param(
    [string]$Profile = ""
)

$ErrorActionPreference = "Stop"
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$OutputEncoding = $Utf8NoBom
[Console]::OutputEncoding = $Utf8NoBom
$env:PYTHONDONTWRITEBYTECODE = "1"
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

if (-not [string]::IsNullOrWhiteSpace($Profile)) {
    $env:NK_MODEL_PROFILE = $Profile.Trim().ToLowerInvariant()
} elseif ([string]::IsNullOrWhiteSpace($env:NK_MODEL_PROFILE)) {
    $env:NK_MODEL_PROFILE = "generation"
} else {
    $env:NK_MODEL_PROFILE = $env:NK_MODEL_PROFILE.Trim().ToLowerInvariant()
}
$ActiveProfile = $env:NK_MODEL_PROFILE
if (@("generation", "standard") -notcontains $ActiveProfile) {
    if (@("carbon", "carbon_gen", "neon", "pro", "argon") -contains $ActiveProfile) {
        Write-Host "[WARN] Profilo legacy '$ActiveProfile' deprecato. Uso profilo canonico 'generation'." -ForegroundColor Yellow
        $ActiveProfile = "generation"
    } elseif ($ActiveProfile -eq "flash") {
        Write-Host "[WARN] Profilo legacy 'flash' deprecato. Uso profilo canonico 'standard'." -ForegroundColor Yellow
        $ActiveProfile = "standard"
    } else {
        Write-Host "[WARN] Profilo '$ActiveProfile' non supportato. Uso fallback su 'generation'." -ForegroundColor Yellow
        $ActiveProfile = "generation"
    }
    $env:NK_MODEL_PROFILE = $ActiveProfile
}

$HubRoot = if (Test-Path "$PSScriptRoot\..\scripts") { (Resolve-Path "$PSScriptRoot\..").Path } else { $PSScriptRoot }
Push-Location $HubRoot
try {
    Write-Host "=========================================================" -ForegroundColor Cyan
    Write-Host "Inizializzazione NK Hub (Core ABI: 1.0.0-Generation)" -ForegroundColor Green
    Write-Host "Profilo: NK_MODEL_PROFILE=$ActiveProfile (supporta generation|standard; default generation)" -ForegroundColor Cyan
    Write-Host "=========================================================" -ForegroundColor Cyan

    $ParentAgentsDir = Join-Path $HubRoot "..\.agents"
    if (-not (Test-Path $ParentAgentsDir)) {
        New-Item -ItemType Directory -Path $ParentAgentsDir -Force | Out-Null
    }

    $SkillsJsonPath = Join-Path $ParentAgentsDir "skills.json"
    $SkillsContent = "{`n  `"entries`": [`n    {`n      `"path`": `"NK_Hub/.agents/skills`"`n    }`n  ]`n}`n"
    if (-not (Test-Path $SkillsJsonPath) -or (([string](Get-Content $SkillsJsonPath -Raw -ErrorAction SilentlyContinue)).Trim() -in @("", "{}"))) {
        [System.IO.File]::WriteAllText($SkillsJsonPath, $SkillsContent, $Utf8NoBom)
        Write-Host "[OK] Configurato file manifesto ../.agents/skills.json." -ForegroundColor Green
    }

    $PluginsJsonPath = Join-Path $ParentAgentsDir "plugins.json"
    $PluginsContent = "{`n  `"entries`": [`n    {`n      `"path`": `"NK_Hub/.agents/plugins`"`n    }`n  ]`n}`n"
    if (-not (Test-Path $PluginsJsonPath) -or (([string](Get-Content $PluginsJsonPath -Raw -ErrorAction SilentlyContinue)).Trim() -in @("", "{}"))) {
        [System.IO.File]::WriteAllText($PluginsJsonPath, $PluginsContent, $Utf8NoBom)
        Write-Host "[OK] Configurato file manifesto ../.agents/plugins.json." -ForegroundColor Green
    }

    $RootBridgeDst = Join-Path $ParentAgentsDir "AGENTS.md"
    $RootBridgeSrc = Join-Path $HubRoot "nk_docs_and_setup/root_bridge_AGENTS.md"
    if (Test-Path $RootBridgeSrc) {
        $SrcBridgeText = [System.IO.File]::ReadAllText($RootBridgeSrc, [System.Text.Encoding]::UTF8)
        $DstBridgeText = if (Test-Path $RootBridgeDst) { [System.IO.File]::ReadAllText($RootBridgeDst, [System.Text.Encoding]::UTF8) } else { $null }
        if ($SrcBridgeText -cne $DstBridgeText) {
            [System.IO.File]::WriteAllText($RootBridgeDst, $SrcBridgeText, $Utf8NoBom)
            if ($null -eq $DstBridgeText) {
                Write-Host "[OK] Creato bridge radice ../.agents/AGENTS.md." -ForegroundColor Green
            } else {
                Write-Host "[OK] Sincronizzato bridge radice ../.agents/AGENTS.md da root_bridge_AGENTS.md." -ForegroundColor Green
            }
        } else {
            Write-Host "[OK] Bridge radice ../.agents/AGENTS.md allineato." -ForegroundColor Green
        }
    }

    $BridgeSyncPairs = @(
        @{ Src = ".agents/workflows/validate.md"; Dst = "workflows/validate.md" },
        @{ Src = ".agents/rules/code_shape_and_hygiene.md"; Dst = "rules/code_shape_and_hygiene.md" }
    )
    foreach ($Pair in $BridgeSyncPairs) {
        $PairSrc = Join-Path $HubRoot $Pair.Src
        $PairDst = Join-Path $ParentAgentsDir $Pair.Dst
        if (Test-Path $PairSrc) {
            $PairDstDir = Split-Path -Path $PairDst -Parent
            if (-not (Test-Path $PairDstDir)) {
                New-Item -ItemType Directory -Path $PairDstDir -Force | Out-Null
            }
            $SrcPairText = [System.IO.File]::ReadAllText($PairSrc, [System.Text.Encoding]::UTF8)
            $DstPairText = if (Test-Path $PairDst) { [System.IO.File]::ReadAllText($PairDst, [System.Text.Encoding]::UTF8) } else { $null }
            if ($SrcPairText -cne $DstPairText) {
                [System.IO.File]::WriteAllText($PairDst, $SrcPairText, $Utf8NoBom)
                Write-Host "[OK] Sincronizzato ../.agents/$($Pair.Dst)." -ForegroundColor Green
            }
        }
    }

    if (Test-Path ".agents") {
        $agentsItem = Get-Item ".agents" -Force
        $agentsItem.Attributes = $agentsItem.Attributes -band (-bnot [System.IO.FileAttributes]::Hidden)
        Write-Host "[OK] Cartella .agents/ configurata (4 Sub-Agenti Nativi, 6 Skill Playbook, 23 script in scripts/, 3 lock unificati, 5 nodi [0]..[4])." -ForegroundColor Green
    }

    if (Test-Path ".agents/AGENTS.md") {
        Write-Host "[OK] Regolamento .agents/AGENTS.md attivo nel workspace (NK_MODEL_PROFILE=$ActiveProfile)." -ForegroundColor Green
    } else {
        Write-Host "[WARN] File .agents/AGENTS.md non trovato." -ForegroundColor Yellow
    }

    if (Test-Path ".agents/plugins/nk-gate/mcp_config.json") {
        Write-Host "[OK] mcp_config.json presente (MCP disabilitato in LeanCore v5.1)." -ForegroundColor Green
    }

    $ReqFile = if (Test-Path "nk_docs_and_setup/requirements.txt") { "nk_docs_and_setup/requirements.txt" } elseif (Test-Path "requirements.txt") { "requirements.txt" } else { $null }
    if ($ReqFile) {
        Write-Host "[INFO] Installazione dipendenze da $ReqFile..." -ForegroundColor Cyan
        python -B -u -m pip install --disable-pip-version-check -r $ReqFile
        if ($LASTEXITCODE -ne 0) { throw "Installazione dipendenze fallita ($LASTEXITCODE)." }
        Write-Host "[OK] Dipendenze installate con successo." -ForegroundColor Green
    }

    $AnchorDir = Join-Path $HubRoot "nk_tracking\anchor"
    $AnchorFile = Join-Path $AnchorDir "session_anchor.jsonl"
    foreach ($reqDir in @((Join-Path $HubRoot ".staging\lanes"), (Join-Path $HubRoot "nk_tracking\manifests"), $AnchorDir)) {
        if (-not (Test-Path $reqDir)) {
            New-Item -ItemType Directory -Path $reqDir -Force | Out-Null
        }
    }
    if (-not (Test-Path $AnchorFile)) {
        $InitUtc = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
        $AnchorInit = "{`"event`":`"INSTALLER_INITIALIZED`",`"timestamp`":`"$InitUtc`",`"status`":`"INITIALIZED`"}`n"
        [System.IO.File]::WriteAllText($AnchorFile, $AnchorInit, $Utf8NoBom)
        Write-Host "[OK] Inizializzato session_anchor.jsonl canonico." -ForegroundColor Green
    }
    if ((Test-Path "scripts/_internal/nk_common/session_grant_store.py") -and (Test-Path "scripts/_internal/nk_common/command_ledger.py") -and (Test-Path "scripts/_internal/nk_common/governance_seal.py")) {
        python -S -B -u -c "import sys; sys.path.insert(0, 'scripts'); from _internal.nk_common.governance_seal import ensure_governance_lock_hmac_key; from _internal.nk_common.session_grant_store import ensure_session_grant_hmac_key; from _internal.nk_common.command_ledger import ensure_report_signing_hmac_key; print('[HMAC-KEYS]', ensure_governance_lock_hmac_key(repo_root='.'), ensure_session_grant_hmac_key(), ensure_report_signing_hmac_key())"
        if ($LASTEXITCODE -ne 0) { throw "Inizializzazione chiavi HMAC S-OMEGA / EX-06 fallita ($LASTEXITCODE)." }
    }
    if ((Test-Path "scripts/nk_transcript_tools.py") -and (Test-Path "nk_tracking/governance_lock.json")) {
        python -B -u scripts/nk_transcript_tools.py oracle-lock verify --lock-file nk_tracking/governance_lock.json --target scripts --manifest-only
        if ($LASTEXITCODE -ne 0) { throw "Verifica statica governance_lock.json fallita ($LASTEXITCODE)." }
        python -B -u scripts/nk_transcript_tools.py oracle-lock seal-local --lock-file nk_tracking/governance_lock.json --target scripts
        if ($LASTEXITCODE -ne 0) { throw "Sigillatura locale EX-06 governance_lock.json fallita ($LASTEXITCODE)." }
    }
    if (Test-Path "scripts/rsi_convergence_engine.py") {
        python -B -u -c "import sys; sys.path.insert(0, 'scripts'); from rsi_convergence_engine import ensure_canary_holdout_file; print('[CANARY-INIT]', ensure_canary_holdout_file())"
        if ($LASTEXITCODE -ne 0) { throw "Inizializzazione canary holdout fallita ($LASTEXITCODE)." }
    }

    if (Test-Path "scripts/nk_session_bootstrap.py") {
        python -B -u scripts/nk_session_bootstrap.py
        if ($LASTEXITCODE -ne 0) { throw "Bootstrap di sessione fallito ($LASTEXITCODE)." }
    }
    if (Test-Path "scripts/nk_session_handoff.py") {
        python -B -u scripts/nk_session_handoff.py --verify-registry
        if ($LASTEXITCODE -ne 0) { throw "Verifica registro fallita ($LASTEXITCODE)." }
    }
    if (Test-Path "scripts/adr_engine.py") {
        python -B -u scripts/adr_engine.py --verify --check-invariants --root $HubRoot --json
        if ($LASTEXITCODE -ne 0) { throw "Verifica Dual-Track ADR fallita ($LASTEXITCODE)." }
    }
    if (Test-Path "scripts/_internal/nk_common/code_shape.py") {
        python -B -u scripts/_internal/nk_common/code_shape.py --check
        if ($LASTEXITCODE -ne 0) { throw "Verifica code_shape.py fallita ($LASTEXITCODE)." }
    }
    if (Test-Path "tests/test_g0_p0_fast.py") {
        Write-Host "[INFO] Esecuzione smoke P0 pytest diretto (LeanCore v5.1)..." -ForegroundColor Cyan
        python -B -u -m pytest tests/test_g0_p0_fast.py -p no:cacheprovider -q --tb=short
        if ($LASTEXITCODE -ne 0) { throw "Smoke P0 pytest fallito ($LASTEXITCODE)." }
    } elseif (Test-Path "tests") {
        Write-Host "[INFO] Esecuzione verifica reale pytest..." -ForegroundColor Cyan
        python -B -u -m pytest tests -p no:cacheprovider -q --tb=short
        if ($LASTEXITCODE -ne 0) { throw "Suite pytest fallita ($LASTEXITCODE)." }
    }

    Write-Host "[OK] NK Hub (LeanCore v5.1) verificato con successo." -ForegroundColor Cyan
} finally {
    Pop-Location
}
