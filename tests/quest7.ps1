$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
Push-Location (Split-Path -Parent $PSScriptRoot)

function Invoke-Docker {
    & docker @args
    if ($LASTEXITCODE -ne 0) { throw "Docker command failed: $($args -join ' ')" }
}

function Assert-That($Condition, $Message) {
    if (-not $Condition) { throw $Message }
}

$suffix = [guid]::NewGuid().ToString('N').Substring(0, 12)
$database = "quest7_$suffix"
$restored = "quest7_restored_$suffix"
$directory = "/backups/quest7-$suffix"
$clock = [Diagnostics.Stopwatch]::StartNew()
try {
    $migrationOutput = Get-Content -Raw tests/quest7_migrations.py | docker compose exec -T -e "QUEST7_DATABASE=$database" backend python -
    if ($LASTEXITCODE -ne 0) { throw 'Migration verification failed' }
    $migrations = $migrationOutput | ConvertFrom-Json
    $archive = (Invoke-Docker compose exec -T storage backup.sh $database).Trim()
    Invoke-Docker compose exec -T storage restore.sh $archive $restored
    $query = 'SELECT u.name,p.title,o.book,v.option_id FROM votes v JOIN users u ON u.id=v.user_id JOIN polls p ON p.id=v.poll_id JOIN options o ON o.id=v.option_id WHERE v.poll_id=10001; SELECT count(*) FROM schema_migrations;'
    $sourceRows = @(Invoke-Docker compose exec -T storage psql -U bookclub -d $database -Atc $query)
    $restoredRows = @(Invoke-Docker compose exec -T storage psql -U bookclub -d $restored -Atc $query)
    Assert-That (($sourceRows -join "`n") -eq ($restoredRows -join "`n")) 'Restored records differ'
    Assert-That ($restoredRows[0] -eq 'quest7-reader|quest7-poll|quest7-book|10001') 'Known vote was not restored'
    Assert-That ([int]$restoredRows[1] -eq @($migrations.history).Count) 'Migration history was not restored'

    & docker compose exec -T storage restore.sh $archive bookclub 2>$null
    Assert-That ($LASTEXITCODE -ne 0) 'Restore must refuse the application database'
    & docker compose exec -T storage restore.sh $archive $restored 2>$null
    Assert-That ($LASTEXITCODE -ne 0) 'Restore must refuse an existing database'

    Invoke-Docker compose exec -T storage mkdir -p $directory
    $old = "$directory/bookclub_$((Get-Date).ToUniversalTime().AddDays(-20).ToString('yyyyMMddTHHmmssZ'))_old001.dump"
    $fresh = "$directory/bookclub_$((Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ'))_new001.dump"
    $oldTime = (Get-Date).ToUniversalTime().AddDays(-20).ToString('yyyyMMddHHmm.ss')
    foreach ($copy in @($old, $fresh)) {
        Invoke-Docker compose exec -T storage sh -c 'cp "$1" "$2"; sha256sum "$2" > "$2.sha256"' sh $archive $copy
    }
    Invoke-Docker compose exec -T storage touch -t $oldTime $old "$old.sha256"
    $dryRun = @(Invoke-Docker compose exec -T storage prune.sh --dry-run $directory)
    Assert-That ($dryRun -contains "DELETE $old") 'Old copy was not listed for removal'
    Assert-That ($dryRun -contains "KEEP $fresh") 'Fresh valid copy was not protected'
    Invoke-Docker compose exec -T storage test -f $old
    $cleanup = @(Invoke-Docker compose exec -T storage prune.sh --apply $directory)
    Invoke-Docker compose exec -T storage sh -c 'test ! -e "$1" && test ! -e "$1.sha256" && test -f "$2" && test -f "$2.sha256"' sh $old $fresh

    # Even when all copies are old, the last valid one must survive cleanup.
    Invoke-Docker compose exec -T storage touch -t $oldTime $fresh "$fresh.sha256"
    $lastCopy = @(Invoke-Docker compose exec -T storage prune.sh --apply $directory)
    Assert-That ($lastCopy -contains "KEEP $fresh") 'Last valid copy was not protected'
    Invoke-Docker compose exec -T storage test -f $fresh

    $badDirectory = "$directory/invalid"
    $bad = "$badDirectory/bookclub_20000101T000000Z_bad001.dump"
    Invoke-Docker compose exec -T storage mkdir -p $badDirectory
    Invoke-Docker compose exec -T storage sh -c 'printf broken > "$1"; sha256sum "$1" > "$1.sha256"' sh $bad
    & docker compose exec -T storage prune.sh --apply $badDirectory 2>$null
    Assert-That ($LASTEXITCODE -ne 0) 'Cleanup must refuse a directory without valid copies'
    Invoke-Docker compose exec -T storage test -f $bad

    $tampered = "$directory/bookclub_20000101T000000Z_bad002.dump"
    Invoke-Docker compose exec -T storage sh -c 'cp "$1" "$2"; cp "$1.sha256" "$2.sha256"; printf tampered >> "$2"' sh $archive $tampered
    $rejectedDatabase = "quest7_rejected_$suffix"
    & docker compose exec -T storage restore.sh $tampered $rejectedDatabase 2>$null
    Assert-That ($LASTEXITCODE -ne 0) 'Restore must reject a damaged checksum'
    $rejectedCount = Invoke-Docker compose exec -T storage psql -U bookclub -d bookclub -Atc "SELECT count(*) FROM pg_database WHERE datname='$rejectedDatabase';"
    Assert-That ($rejectedCount -eq '0') 'Invalid archive must be rejected before database creation'

    $clock.Stop()
    $report = [ordered]@{
        checked_at = (Get-Date).ToUniversalTime().ToString('o')
        migrations = $migrations
        backup = $archive
        restored_database = $restored
        restored_rows = $restoredRows
        restore_rejects_live_and_existing_databases = $true
        cleanup_dry_run = $dryRun
        cleanup_applied = $cleanup
        last_valid_copy_kept = $true
        cleanup_without_valid_backup_rejected = $true
        corrupted_backup_restore_rejected = $true
        elapsed_seconds = [math]::Round($clock.Elapsed.TotalSeconds, 3)
    }
    New-Item -ItemType Directory -Path test-results -Force | Out-Null
    $report | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath test-results/quest7.json -Encoding utf8
    $report | ConvertTo-Json -Depth 8
} finally {
    # Only this run's two explicitly named temporary databases are removed.
    foreach ($name in @($restored, $database)) {
        if ($name -notmatch '^quest7_[a-z0-9_]+$') { throw 'Unsafe test database name' }
        Invoke-Docker compose exec -T storage dropdb -U bookclub --if-exists --force $name
    }
    Pop-Location
}
