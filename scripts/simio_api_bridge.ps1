param(
    [Parameter(Mandatory = $true)]
    [string]$Action,

    [string]$PayloadJson = "{}"
)

$ErrorActionPreference = "Stop"

function Write-JsonResult {
    param([object]$Value)
    $Value | ConvertTo-Json -Depth 20 -Compress
}

function Get-PropValue {
    param([object]$Object, [string]$Name)
    if ($null -eq $Object) { return $null }
    $prop = $Object.GetType().GetProperty($Name)
    if ($null -eq $prop) { return $null }
    return $prop.GetValue($Object)
}

function Invoke-FirstMethod {
    param(
        [object]$Target,
        [string[]]$Names,
        [object[]]$Arguments = @(),
        [switch]$Static
    )
    $flags = [System.Reflection.BindingFlags]"Public,NonPublic"
    if ($Static) {
        $flags = $flags -bor [System.Reflection.BindingFlags]::Static
        $type = [type]$Target
    } else {
        $flags = $flags -bor [System.Reflection.BindingFlags]::Instance
        $type = $Target.GetType()
    }
    foreach ($name in $Names) {
        $methods = $type.GetMethods($flags) | Where-Object { $_.Name -eq $name } | Sort-Object { $_.GetParameters().Count }
        foreach ($method in $methods) {
            $parameters = $method.GetParameters()
            if ($parameters.Count -ne $Arguments.Count) { continue }
            try {
                return @{
                    Invoked = $true
                    Name = $method.Name
                    Signature = $method.ToString()
                    Value = $method.Invoke($(if ($Static) { $null } else { $Target }), $Arguments)
                }
            } catch {
                continue
            }
        }
    }
    return @{ Invoked = $false; Name = $null; Signature = $null; Value = $null }
}

function Find-SimioInstall {
    param([string]$ExplicitPath)
    $candidates = @()
    if ($ExplicitPath) { $candidates += $ExplicitPath }
    $candidates += @(
        "D:\Program Files\Simio LLC\Simio",
        "C:\Program Files\Simio LLC\Simio",
        "C:\Program Files (x86)\Simio LLC\Simio"
    )
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath (Join-Path $candidate "SimioAPI.dll"))) {
            return (Resolve-Path -LiteralPath $candidate).Path
        }
    }
    return $null
}

function Load-SimioAssemblies {
    param([string]$InstallPath, [bool]$Deep = $false)
    $loaded = @()
    $failed = @()
    $assemblyNames = @("SimioEnums.dll", "SimioTypes.dll", "SimioAPI.dll")
    if ($Deep) {
        $assemblyNames += @("Simio.dll", "SimioDLL.dll", "SimioAPI.Extensions.dll", "SimioReplicationRunner.dll")
    }
    foreach ($name in $assemblyNames) {
        $path = Join-Path $InstallPath $name
        if (-not (Test-Path -LiteralPath $path)) { continue }
        try {
            [System.Reflection.Assembly]::LoadFrom($path) | Out-Null
            $loaded += $name
        } catch {
            $failed += @{ Name = $name; Error = $_.Exception.Message }
        }
    }
    return @{ Loaded = $loaded; Failed = $failed }
}

function Get-TypesSafely {
    param([System.Reflection.Assembly]$Assembly)
    try {
        return $Assembly.GetTypes()
    } catch [System.Reflection.ReflectionTypeLoadException] {
        return $_.Exception.Types | Where-Object { $null -ne $_ }
    }
}

function Probe-SimioApi {
    param([object]$Payload)
    $install = Find-SimioInstall $Payload.simio_install_path
    if (-not $install) {
        return @{ ok = $false; action = "probe"; error = "Simio install path was not found." }
    }
    $deep = [bool]$Payload.deep_probe
    if (-not $deep) {
        $files = @()
        foreach ($name in @("SimioAPI.dll", "Simio.dll", "SimioDLL.dll", "SimioAPI.Extensions.dll", "SimioReplicationRunner.dll", "SimioServerAPI.dll", "Simio.runtimeconfig.json")) {
            $path = Join-Path $install $name
            $item = Get-Item -LiteralPath $path -ErrorAction SilentlyContinue
            $files += @{ Name = $name; Path = $path; Exists = ($null -ne $item); Size = $(if ($item) { $item.Length } else { $null }) }
        }
        return @{
            ok = $true
            action = "probe"
            simio_install_path = $install
            loaded = @()
            failed = @()
            files = $files
            candidate_types = @()
            candidate_factory_methods = @()
            known_interfaces = @("SimioAPI.IPlan.RunPlan()", "SimioAPI.IPlan.RunPlan(RunPlanOptions)", "SimioAPI.IExperiment.Run()")
            deep_probe = $false
            note = "Lightweight probe does not load Simio assemblies. Pass deep_probe=true for reflection; deep probing may be slow for some installations."
        }
    }
    $load = Load-SimioAssemblies $install $deep
    $assemblies = [AppDomain]::CurrentDomain.GetAssemblies() | Where-Object {
        if ($deep) {
            $_.GetName().Name -like "Simio*"
        } else {
            $_.GetName().Name -in @("SimioAPI", "SimioAPI.Extensions", "SimioReplicationRunner")
        }
    }
    $types = @()
    foreach ($assembly in $assemblies) {
        foreach ($type in (Get-TypesSafely $assembly)) {
            if ($type.FullName -match "Project|Experiment|Plan|Replication|Factory|License") {
                $types += $type
            }
        }
    }
    $methods = Find-StaticMethods @("LoadProject", "OpenProject", "Load", "SaveProject", "Save", "IsLicensed", "Shutdown") $deep
    return @{
        ok = $true
        action = "probe"
        simio_install_path = $install
        loaded = $load.Loaded
        failed = $load.Failed
        candidate_types = @($types | Select-Object -First 80 | ForEach-Object { $_.FullName })
        candidate_factory_methods = $methods
        deep_probe = $deep
    }
}

function Find-StaticMethods {
    param([string[]]$Names, [bool]$Deep = $false)
    $matches = @()
    $assemblies = [AppDomain]::CurrentDomain.GetAssemblies() | Where-Object {
        if ($Deep) {
            $_.GetName().Name -like "Simio*"
        } else {
            $_.GetName().Name -in @("SimioAPI", "SimioAPI.Extensions", "SimioReplicationRunner")
        }
    }
    foreach ($assembly in $assemblies) {
        foreach ($type in (Get-TypesSafely $assembly)) {
            foreach ($method in $type.GetMethods([System.Reflection.BindingFlags]"Public,NonPublic,Static")) {
                if ($Names -contains $method.Name) {
                    $matches += @{ Type = $type.FullName; Name = $method.Name; Signature = $method.ToString() }
                }
            }
        }
    }
    return $matches
}

function Invoke-ProjectLoad {
    param([string]$ModelPath)
    foreach ($methodInfo in (Find-StaticMethods @("LoadProject", "OpenProject", "Load") $true)) {
        $type = [type]::GetType($methodInfo.Type)
        if (-not $type) {
            foreach ($assembly in ([AppDomain]::CurrentDomain.GetAssemblies() | Where-Object { $_.GetName().Name -like "Simio*" })) {
                $type = $assembly.GetType($methodInfo.Type, $false)
                if ($type) { break }
            }
        }
        if (-not $type) { continue }
        foreach ($method in ($type.GetMethods([System.Reflection.BindingFlags]"Public,NonPublic,Static") | Where-Object { $_.Name -eq $methodInfo.Name })) {
            $parameters = $method.GetParameters()
            if ($parameters.Count -eq 1 -and $parameters[0].ParameterType.FullName -eq "System.String") {
                try {
                    return @{ Invoked = $true; Type = $type.FullName; Signature = $method.ToString(); Value = $method.Invoke($null, @($ModelPath)) }
                } catch {
                    continue
                }
            }
        }
    }
    return @{ Invoked = $false; Type = $null; Signature = $null; Value = $null }
}

function Invoke-ProjectSave {
    param([object]$Project, [string]$ResultModelPath)
    foreach ($methodInfo in (Find-StaticMethods @("SaveProject", "Save") $true)) {
        $type = $null
        foreach ($assembly in ([AppDomain]::CurrentDomain.GetAssemblies() | Where-Object { $_.GetName().Name -like "Simio*" })) {
            $type = $assembly.GetType($methodInfo.Type, $false)
            if ($type) { break }
        }
        if (-not $type) { continue }
        foreach ($method in ($type.GetMethods([System.Reflection.BindingFlags]"Public,NonPublic,Static") | Where-Object { $_.Name -eq $methodInfo.Name })) {
            $parameters = $method.GetParameters()
            if ($parameters.Count -eq 2 -and $parameters[1].ParameterType.FullName -eq "System.String") {
                try {
                    $method.Invoke($null, @($Project, $ResultModelPath)) | Out-Null
                    return @{ Invoked = $true; Signature = $method.ToString() }
                } catch {
                    continue
                }
            }
        }
    }
    $instanceSave = Invoke-FirstMethod -Target $Project -Names @("Save", "SaveAs") -Arguments @($ResultModelPath)
    return @{ Invoked = $instanceSave.Invoked; Signature = $instanceSave.Signature }
}

function New-RunPlanOptions {
    param([bool]$AllowDesignErrors)
    foreach ($assembly in ([AppDomain]::CurrentDomain.GetAssemblies() | Where-Object { $_.GetName().Name -like "Simio*" })) {
        $type = $assembly.GetType("SimioAPI.RunPlanOptions", $false)
        if (-not $type) { continue }
        try {
            $options = [Activator]::CreateInstance($type)
            foreach ($name in @("AllowDesignErrors", "AllowDesignErrorsDuringRun", "IgnoreDesignErrors")) {
                $prop = $type.GetProperty($name)
                if ($prop -and $prop.CanWrite) {
                    $prop.SetValue($options, $AllowDesignErrors)
                }
            }
            return $options
        } catch {
            return $null
        }
    }
    return $null
}

function Select-Model {
    param([object]$Project, [string]$ModelName)
    $candidates = @()
    foreach ($propName in @("Models", "ModelList")) {
        $models = Get-PropValue $Project $propName
        if ($models) {
            foreach ($model in $models) {
                $name = Get-PropValue $model "Name"
                $plan = Get-PropValue $model "Plan"
                $candidates += @{ Name = $name; Model = $model; HasPlan = ($null -ne $plan); Source = $propName }
            }
        }
    }
    if ($candidates.Count -eq 0) {
        return @{ Selected = $null; Available = @(); Reason = "No model collection was found." }
    }
    if ($ModelName) {
        $match = $candidates | Where-Object { $_.Name -eq $ModelName } | Select-Object -First 1
        return @{ Selected = $match.Model; Available = @($candidates | ForEach-Object { @{ Name = $_.Name; HasPlan = $_.HasPlan; Source = $_.Source } }); Reason = "Selected by requested model_name." }
    }
    $preferred = $candidates | Where-Object { $_.Name -eq "Model" -and $_.HasPlan } | Select-Object -First 1
    if (-not $preferred) { $preferred = $candidates | Where-Object { $_.Name -ne "ModelEntity" -and $_.HasPlan } | Select-Object -First 1 }
    if (-not $preferred) { $preferred = $candidates | Select-Object -First 1 }
    return @{ Selected = $preferred.Model; Available = @($candidates | ForEach-Object { @{ Name = $_.Name; HasPlan = $_.HasPlan; Source = $_.Source } }); Reason = "Selected first preferred model with a plan." }
}

function Run-SimioPlan {
    param([object]$Payload)
    $install = Find-SimioInstall $Payload.simio_install_path
    if (-not $install) {
        return @{ ok = $false; action = "run-plan"; error = "Simio install path was not found." }
    }
    $modelPath = [string]$Payload.model_path
    if (-not (Test-Path -LiteralPath $modelPath)) {
        return @{ ok = $false; action = "run-plan"; error = "Model path does not exist."; model_path = $modelPath }
    }
    $load = Load-SimioAssemblies $install $true
    $projectLoad = Invoke-ProjectLoad $modelPath
    if (-not $projectLoad.Invoked -or -not $projectLoad.Value) {
        return @{ ok = $false; action = "run-plan"; loaded = $load.Loaded; failed = $load.Failed; candidate_load_methods = (Find-StaticMethods @("LoadProject", "OpenProject", "Load") $false); error = "No compatible project load method succeeded." }
    }
    $project = $projectLoad.Value
    $selection = Select-Model $project ([string]$Payload.model_name)
    $model = $selection.Selected
    if (-not $model) {
        return @{
            ok = $false
            action = "run-plan"
            statuses = @{ project_loaded = $true; model_selected = $false; plan_run_completed = $false; result_saved = $false }
            model_selection = @{ available = $selection.Available; reason = $selection.Reason }
            error = "No model could be selected."
        }
    }
    $plan = Get-PropValue $model "Plan"
    if (-not $plan) {
        return @{
            ok = $false
            action = "run-plan"
            statuses = @{ project_loaded = $true; model_selected = $true; plan_run_completed = $false; result_saved = $false }
            model_selection = @{ available = $selection.Available; reason = $selection.Reason; selected = (Get-PropValue $model "Name") }
            error = "Selected model does not expose a Plan property."
        }
    }
    $options = New-RunPlanOptions ([bool]$Payload.allow_design_errors)
    $run = @{ Invoked = $false; Signature = $null }
    if ($options) {
        $run = Invoke-FirstMethod -Target $plan -Names @("RunPlan") -Arguments @($options)
    }
    if (-not $run.Invoked) {
        $run = Invoke-FirstMethod -Target $plan -Names @("RunPlan", "Run") -Arguments @()
    }
    $planCompleted = $run.Invoked
    $saveResult = $false
    $resultModelPath = [string]$Payload.result_model_path
    if ($planCompleted -and $Payload.save_result_model -and $resultModelPath) {
        $save = Invoke-ProjectSave $project $resultModelPath
        $saveResult = $save.Invoked -and (Test-Path -LiteralPath $resultModelPath)
    }
    return @{
        ok = $planCompleted
        action = "run-plan"
        backend = "local_dotnet"
        simio_install_path = $install
        model_path = $modelPath
        result_model_path = $(if ($resultModelPath) { $resultModelPath } else { $null })
        design_errors_allowed = [bool]$Payload.allow_design_errors
        statuses = @{
            project_loaded = $true
            model_selected = $true
            plan_run_completed = $planCompleted
            result_saved = $saveResult
        }
        project_load_type = $projectLoad.Type
        project_load_method = $projectLoad.Signature
        plan_run_method = $run.Signature
        model_selection = @{ available = $selection.Available; reason = $selection.Reason; selected = (Get-PropValue $model "Name") }
        warnings = $(if ($Payload.allow_design_errors) { @("Design-error tolerance was requested; treat this as diagnostic evidence only.") } else { @() })
    }
}

try {
    $payload = $PayloadJson | ConvertFrom-Json
    switch ($Action) {
        "probe" { Write-JsonResult (Probe-SimioApi $payload) }
        "run-plan" { Write-JsonResult (Run-SimioPlan $payload) }
        default { Write-JsonResult @{ ok = $false; action = $Action; error = "Unknown action." } }
    }
} catch {
    Write-JsonResult @{
        ok = $false
        action = $Action
        error = $_.Exception.Message
        type = $_.Exception.GetType().FullName
        stack = $_.ScriptStackTrace
    }
}
