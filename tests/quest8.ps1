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

function Get-JobRow($JobId) {
    $json = Invoke-Docker compose exec -T storage sh -c 'exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "$1"' sh "SELECT row_to_json(j) FROM report_jobs j WHERE id='$JobId';"
    return $json | ConvertFrom-Json
}

function Wait-For($Check, $Message, $Seconds = 30) {
    $timer = [Diagnostics.Stopwatch]::StartNew()
    while ($timer.Elapsed.TotalSeconds -lt $Seconds) {
        if (& $Check) { return }
        Start-Sleep -Milliseconds 150
    }
    throw $Message
}

$suffix = [guid]::NewGuid().ToString('N').Substring(0, 12)
$fixtureId = -[int]::Parse($suffix.Substring(0, 7), [Globalization.NumberStyles]::HexNumber) - 1
$otherId = $fixtureId - 1
$outsiderId = $fixtureId - 2
$oldContainer = "quest8-old-$suffix"
$created = $false
$workerWasRunning = $false
$transcriptStarted = $false
try {
    New-Item -ItemType Directory -Path test-results -Force | Out-Null
    Start-Transcript -Path test-results/quest8.log -Force | Out-Null
    $transcriptStarted = $true
    $running = @(Invoke-Docker compose ps --status running --services)
    $workerWasRunning = $running -contains 'worker'
    if ($workerWasRunning) { Invoke-Docker compose stop worker }
    Get-Content -Raw tests/test_worker.py | docker compose run --rm -T --no-deps --entrypoint python worker -
    if ($LASTEXITCODE -ne 0) { throw 'Worker checks failed' }
    $base = 'http://' + (Invoke-Docker compose port frontend 80).Trim()
    $headers = @{ 'X-User-Id' = "$fixtureId" }
    $otherHeaders = @{ 'X-User-Id' = "$otherId" }
    $outsiderHeaders = @{ 'X-User-Id' = "$outsiderId" }
    $sql = "BEGIN; INSERT INTO users VALUES ($fixtureId,'quest8 author'),($otherId,'quest8 member'),($outsiderId,'quest8 outsider'); INSERT INTO clubs VALUES ($fixtureId,'quest8 club'); INSERT INTO memberships VALUES ($fixtureId,$fixtureId),($fixtureId,$otherId); INSERT INTO polls VALUES ($fixtureId,$fixtureId,'quest8 CSV report',now()+interval '1 hour'); INSERT INTO options VALUES ($fixtureId,$fixtureId,'Book, ""A""'),($otherId,$fixtureId,'=2+2'); INSERT INTO votes(poll_id,user_id,option_id) VALUES ($fixtureId,$fixtureId,$fixtureId); COMMIT;"
    Invoke-Docker compose exec -T storage sh -c 'exec psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "$1"' sh $sql
    $created = $true

    $forbidden = Invoke-WebRequest "$base/polls/$fixtureId/reports" -Method Post -Headers $outsiderHeaders -SkipHttpErrorCheck
    Assert-That ($forbidden.StatusCode -eq 403) 'Outsider must not enqueue a report'

    Write-Output 'NORMAL: expect queued -> succeeded; a later vote must not change the saved snapshot.'
    $normal = Invoke-RestMethod "$base/polls/$fixtureId/reports" -Method Post -Headers $headers
    $queued = Invoke-RestMethod "$base$($normal.status_url)" -Headers $headers
    Assert-That ($queued.status -eq 'queued' -and $queued.attempt -eq 0) 'Initial queued state missing'
    $private = Invoke-WebRequest "$base$($normal.status_url)" -Headers $otherHeaders -SkipHttpErrorCheck
    Assert-That ($private.StatusCode -eq 403) 'Another member must not read the author report'
    $wrongPoll = Invoke-WebRequest "$base/polls/1/reports/$($normal.job_id)" -Headers $headers -SkipHttpErrorCheck
    Assert-That ($wrongPoll.StatusCode -eq 404) 'Report must belong to its poll'
    $null = Invoke-RestMethod "$base/polls/$fixtureId/vote/$otherId" -Method Post -Headers $otherHeaders
    $normalLogs = @(Invoke-Docker compose run --rm -T --no-deps worker --once --job-id $normal.job_id --work-seconds 0)
    $normalResult = Invoke-RestMethod "$base$($normal.status_url)" -Headers $headers
    Assert-That ($normalResult.status -eq 'succeeded' -and $normalResult.result.total_votes -eq 1) 'Report did not preserve its snapshot'
    Assert-That ($normalResult.process_count -eq 1) 'Normal report committed more than once'
    Assert-That ($normalResult.result.csv.Contains('"Book, ""A""",1')) 'CSV quoting is incorrect'
    Assert-That ($normalResult.result.csv.Contains("'=2+2,0")) 'Spreadsheet formula was not escaped'

    Write-Output 'CRASH: expect committed claim, no result; after lease expiry the SAME job gets attempt 2 and one result.'
    $crash = Invoke-RestMethod "$base/polls/$fixtureId/reports" -Method Post -Headers $headers
    $crashLogs = @(& docker compose run --rm -T --no-deps worker --once --job-id $crash.job_id --lease-seconds 3 --work-seconds 0 --crash-after-claim)
    Assert-That ($LASTEXITCODE -eq 2) 'Crash worker must exit with code 2'
    $afterCrash = Get-JobRow $crash.job_id
    Assert-That ($afterCrash.status -eq 'running' -and $afterCrash.attempt -eq 1 -and $null -eq $afterCrash.result -and $afterCrash.process_count -eq 0) 'Crash state was not preserved'
    Wait-For {
        $expired = Invoke-Docker compose exec -T storage sh -c 'exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "$1"' sh "SELECT lease_until<=clock_timestamp() FROM report_jobs WHERE id='$($crash.job_id)';"
        $expired -eq 't'
    } 'Crash lease did not expire'
    $recoveryLogs = @(Invoke-Docker compose run --rm -T --no-deps worker --once --job-id $crash.job_id --work-seconds 0)
    $recovered = Get-JobRow $crash.job_id
    Assert-That ($recovered.status -eq 'succeeded' -and $recovered.attempt -eq 2 -and $recovered.process_count -eq 1) 'Same crashed job was not recovered once'
    Assert-That ($afterCrash.claim_token -ne $recovered.claim_token) 'Recovery did not rotate claim token'

    Write-Output 'STALE OWNER: expect worker B to finish the same job; delayed worker A must log stale_owner and change nothing.'
    $stale = Invoke-RestMethod "$base/polls/$fixtureId/reports" -Method Post -Headers $headers
    $null = Invoke-Docker compose run -d --name $oldContainer --no-deps worker --once --job-id $stale.job_id --lease-seconds 3 --work-seconds 0 --delay-after-claim 15
    Wait-For { (Get-JobRow $stale.job_id).status -eq 'running' } 'Old worker never claimed the job'
    $oldClaim = Get-JobRow $stale.job_id
    Wait-For {
        $expired = Invoke-Docker compose exec -T storage sh -c 'exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "$1"' sh "SELECT lease_until<=clock_timestamp() FROM report_jobs WHERE id='$($stale.job_id)';"
        $expired -eq 't'
    } 'Old worker lease did not expire'
    $newLogs = @(Invoke-Docker compose run --rm -T --no-deps worker --once --job-id $stale.job_id --work-seconds 0)
    $winner = Get-JobRow $stale.job_id
    Assert-That ($winner.status -eq 'succeeded' -and $winner.attempt -eq 2 -and $winner.process_count -eq 1) 'Second owner failed to finish the job'
    Assert-That ($oldClaim.claim_token -ne $winner.claim_token) 'Second owner did not get a new token'
    Wait-For { (Invoke-Docker inspect --format '{{.State.Running}}' $oldContainer) -eq 'false' } 'Old worker did not finish' 40
    $oldLogs = @(Invoke-Docker logs $oldContainer)
    $afterStale = Get-JobRow $stale.job_id
    Assert-That (($oldLogs -join "`n").Contains('stale_owner')) 'Stale owner rejection was not logged'
    Assert-That (($afterStale.result | ConvertTo-Json -Compress) -eq ($winner.result | ConvertTo-Json -Compress)) 'Stale owner changed the result'
    Assert-That ($afterStale.process_count -eq 1 -and $afterStale.claim_token -eq $winner.claim_token) 'Stale owner changed the committed effect'

    $report = [ordered]@{
        checked_at = (Get-Date).ToUniversalTime().ToString('o')
        fixture_poll_id = $fixtureId
        normal = @{ job_id = $normal.job_id; initial = $queued; final = $normalResult; logs = $normalLogs }
        crash = @{ job_id = $crash.job_id; expected = 'Same job, attempt 2, new token, process_count=1'; after_crash = $afterCrash; final = $recovered; first_logs = $crashLogs; recovery_logs = $recoveryLogs }
        stale = @{ job_id = $stale.job_id; expected = 'B succeeds; A is stale_owner; one committed result'; first_claim = $oldClaim; final = $afterStale; old_logs = $oldLogs; new_logs = $newLogs }
        access_checks_passed = $true
        worker_checks_passed = $true
    }
    $report | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath test-results/quest8.json -Encoding utf8
    Write-Output 'QUEST 8: all three scenarios passed. Evidence: test-results/quest8.json'
} finally {
    & docker rm -f $oldContainer 2>$null | Out-Null
    if ($created) {
        $cleanup = "BEGIN; DELETE FROM report_jobs WHERE poll_id=$fixtureId; DELETE FROM votes WHERE poll_id=$fixtureId; DELETE FROM options WHERE poll_id=$fixtureId; DELETE FROM polls WHERE id=$fixtureId; DELETE FROM memberships WHERE club_id=$fixtureId; DELETE FROM clubs WHERE id=$fixtureId; DELETE FROM users WHERE id IN ($fixtureId,$otherId,$outsiderId); COMMIT;"
        Invoke-Docker compose exec -T storage sh -c 'exec psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "$1"' sh $cleanup
    }
    if ($workerWasRunning) { Invoke-Docker compose start worker }
    if ($transcriptStarted) { Stop-Transcript | Out-Null }
    Pop-Location
}
