# Installs the Claude Code add-ons from the article and logs everything to setup-log.txt
$ErrorActionPreference = 'Continue'
$log = Join-Path $PSScriptRoot 'setup-log.txt'
Start-Transcript -Path $log -Force | Out-Null
$env:CLAUDE_MEM_ONLINE_OPTIN = 'false'

function Step([string]$name, [scriptblock]$cmd) {
    Write-Host ""
    Write-Host "===== $name =====" -ForegroundColor Cyan
    try { & $cmd 2>&1 | Out-Host; Write-Host "exit code: $LASTEXITCODE" }
    catch { Write-Host "ERROR: $($_.Exception.Message)" -ForegroundColor Red }
}

Step 'Environment' {
    "Windows arch: $env:PROCESSOR_ARCHITECTURE"
    "PowerShell: $($PSVersionTable.PSVersion)"
    "Execution policy (CurrentUser): $(Get-ExecutionPolicy -Scope CurrentUser)"
    node -v; node -p "process.arch"; git --version; claude --version
}

Step '1. Claude Code Setup - marketplace' { claude plugin marketplace add anthropics/claude-plugins-official }
Step '1. Claude Code Setup - install'     { claude plugin install claude-code-setup@claude-plugins-official }

Step '2. Task Observer - marketplace' { claude plugin marketplace add rebelytics/one-skill-to-rule-them-all }
Step '2. Task Observer - install'     { claude plugin install task-observer@one-skill-to-rule-them-all }

Step '3. Claude Mem - marketplace' { claude plugin marketplace add thedotmack/claude-mem }
Step '3. Claude Mem - install'     { claude plugin install claude-mem }

Step '4. Grill Me - skill (user level)' {
    npx.cmd --yes skills add https://github.com/mattpocock/skills --skill grill-me -g -a claude-code -y
}

Step 'Check - plugins'   { claude plugin list }
Step 'Check - marketplaces' { claude plugin marketplace list }
Step 'Check - user skills folder' { Get-ChildItem "$env:USERPROFILE\.claude\skills" -ErrorAction SilentlyContinue | Select-Object Name }
Step 'Check - claude-mem doctor' { npx.cmd --yes claude-mem doctor }

Write-Host ""
Write-Host "Done. Log saved to $log" -ForegroundColor Green
Stop-Transcript | Out-Null
