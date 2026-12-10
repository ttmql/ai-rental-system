#Requires -Version 7.0
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [string] $Backup,
    [Parameter(Mandatory)]
    [ValidatePattern('^[a-z][a-z0-9_]{0,62}$')]
    [string] $Database,
    [Parameter(Mandatory)]
    [string] $PgBin,
    [string] $Username = 'postgres',
    [ValidateRange(1, 65535)]
    [int] $Port = 5432
)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$photoDir = Join-Path $project "_build/snapshot-photos/$Database"
$createDb = (Get-Item -LiteralPath (Join-Path $PgBin 'createdb.exe')).FullName
$pgRestore = (Get-Item -LiteralPath (Join-Path $PgBin 'pg_restore.exe')).FullName
if (Test-Path -LiteralPath $photoDir) { throw "Photo directory already exists: $photoDir" }
$backupPath = (Get-Item -LiteralPath $Backup).FullName

$tempPath = Join-Path $project "_build/restore-$([Guid]::NewGuid().ToString('N'))"
$temp = [System.IO.Directory]::CreateDirectory($tempPath)
try {
    $archive = [System.IO.Compression.ZipFile]::OpenRead($backupPath)
    try {
        $manifest = $archive.GetEntry('manifest.json')
        if ($null -eq $manifest) { throw 'The snapshot manifest is missing.' }
        $reader = [System.IO.StreamReader]::new($manifest.Open())
        try { $info = $reader.ReadToEnd() | ConvertFrom-Json }
        finally { $reader.Dispose() }
        $dumpPath = Join-Path $temp.FullName 'rent_ai.dump'
        $stagedPhotos = New-Item -ItemType Directory -Path (Join-Path $temp.FullName 'house-photos')
        foreach ($entry in $archive.Entries) {
            if ($entry.FullName -ceq 'rent_ai.dump') {
                $destination = $dumpPath
            } elseif ($entry.FullName -cmatch '^house-photos/[0-9a-f]{32}\.jpg$') {
                $destination = Join-Path $stagedPhotos.FullName $entry.Name
            } elseif ($entry.FullName -ceq 'manifest.json') {
                continue
            } else {
                throw "Unexpected file in snapshot: $($entry.FullName)"
            }
            [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $destination)
        }
    } finally {
        $archive.Dispose()
    }
    if (-not (Test-Path -LiteralPath $dumpPath -PathType Leaf)) { throw 'The PostgreSQL dump is missing.' }
    if ((Get-FileHash -LiteralPath $dumpPath -Algorithm SHA256).Hash -ine $info.dump_sha256) {
        throw 'The PostgreSQL dump does not match the snapshot manifest.'
    }
    if (@(Get-ChildItem -LiteralPath $stagedPhotos.FullName -File).Count -ne $info.uploaded_photos) {
        throw 'The photo count does not match the snapshot manifest.'
    }

    $connection = @('--host=127.0.0.1', "--port=$Port", "--username=$Username")
    & $createDb @connection '--template=template0' $Database
    if ($LASTEXITCODE -ne 0) { throw "Could not create new database '$Database'. Existing databases were not restored over." }
    # template0 already has an empty public schema. Recreate it only in the database just created above.
    & $pgRestore @connection "--dbname=$Database" '--clean' '--if-exists' '--exit-on-error' '--single-transaction' '--no-owner' '--no-privileges' $dumpPath
    if ($LASTEXITCODE -ne 0) { throw "Restore failed for the newly created database '$Database'. Review the PostgreSQL error before retrying." }

    [System.IO.Directory]::CreateDirectory((Split-Path -Parent $photoDir)) | Out-Null
    [System.IO.Directory]::CreateDirectory($photoDir) | Out-Null
    Get-ChildItem -LiteralPath $stagedPhotos.FullName -File | ForEach-Object {
        [System.IO.File]::Copy($_.FullName, (Join-Path $photoDir $_.Name), $false)
    }
    Write-Output "Restored PostgreSQL database: $Database"
    $created = ([DateTimeOffset]$info.created_utc).ToUniversalTime().ToString('o')
    Write-Output "Snapshot UTC time: $created"
    Write-Output "Application HOUSE_PHOTO_DIR: $photoDir"
} finally {
    foreach ($file in Get-ChildItem -LiteralPath $temp.FullName -File) {
        [System.IO.File]::Delete($file.FullName)
    }
    $photoStage = Join-Path $temp.FullName 'house-photos'
    if (Test-Path -LiteralPath $photoStage -PathType Container) {
        foreach ($file in Get-ChildItem -LiteralPath $photoStage -File) {
            [System.IO.File]::Delete($file.FullName)
        }
        [System.IO.Directory]::Delete($photoStage)
    }
    [System.IO.Directory]::Delete($temp.FullName)
}
