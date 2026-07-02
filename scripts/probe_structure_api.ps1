param(
    [string]$ModelPath = "model\SchedulingBicycleAssembly.spfx",
    [string]$ModelName = "Model",
    [string]$SimioInstallPath = "D:\Program Files\Simio LLC\Simio"
)

$ErrorActionPreference = "Stop"

$api = [System.Reflection.Assembly]::LoadFrom((Join-Path $SimioInstallPath "SimioAPI.dll"))
Get-ChildItem -LiteralPath $SimioInstallPath -Filter "Simio*.dll" | ForEach-Object {
    try {
        [System.Reflection.Assembly]::LoadFrom($_.FullName) | Out-Null
    }
    catch {
    }
}

$factory = [AppDomain]::CurrentDomain.GetAssemblies() |
    ForEach-Object {
        try { $_.GetTypes() } catch { $_.Exception.Types }
    } |
    Where-Object { $_ -and $_.FullName -eq "SimioAPI.SimioProjectFactory" } |
    Select-Object -First 1
$load = $factory.GetMethods([Reflection.BindingFlags]"Public,NonPublic,Static") |
    Where-Object { $_.Name -eq "LoadProject" -and $_.GetParameters().Count -eq 1 } |
    Select-Object -First 1

$project = $load.Invoke($null, @((Resolve-Path -LiteralPath $ModelPath).Path))
$model = $null
foreach ($candidate in $project.Models) {
    if ($candidate.Name -eq $ModelName) {
        $model = $candidate
    }
}
if ($null -eq $model) {
    throw "Model '$ModelName' not found"
}

$types = [AppDomain]::CurrentDomain.GetAssemblies() |
    ForEach-Object {
        try { $_.GetTypes() } catch { $_.Exception.Types }
    } |
    Where-Object {
        $_ -and (
            $_.FullName -match "IntelligentObject|FacilityLocation|ObjectLocation|Link|Node|Location|Objects"
        )
    } |
    Sort-Object FullName |
    Select-Object -First 200 |
    ForEach-Object {
        [pscustomobject]@{
            Type = $_.FullName
            Interfaces = ($_.GetInterfaces() | Select-Object -First 8 -ExpandProperty FullName) -join "; "
            Properties = ($_.GetProperties([Reflection.BindingFlags]"Public,NonPublic,Instance,Static") | Select-Object -First 25 -ExpandProperty Name) -join ", "
            Methods = ($_.GetMethods([Reflection.BindingFlags]"Public,NonPublic,Instance,Static") |
                Where-Object { $_.Name -match "Create|Add|Find|Item|Object|Link|Node|Location|Connect" } |
                Select-Object -First 30 |
                ForEach-Object { $_.ToString() }) -join " | "
        }
    }

$modelProperties = $model.GetType().GetProperties([Reflection.BindingFlags]"Public,NonPublic,Instance") |
    ForEach-Object {
        $valueType = $null
        $count = $null
        try {
            $value = $_.GetValue($model)
            if ($null -ne $value) {
                $valueType = $value.GetType().FullName
                try { $count = $value.Count } catch {}
            }
        }
        catch {
        }
        if ($_.Name -match "Object|Facility|Node|Link|Network" -or $valueType -match "Object|Facility|Node|Link|Network") {
            [pscustomobject]@{
                Property = $_.Name
                PropertyType = $_.PropertyType.FullName
                ValueType = $valueType
                Count = $count
            }
        }
    }

[pscustomobject]@{
    ModelType = $model.GetType().FullName
    ModelProperties = @($modelProperties)
    MatchingTypes = @($types)
} | ConvertTo-Json -Depth 6
