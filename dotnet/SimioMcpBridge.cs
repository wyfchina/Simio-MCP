#nullable enable

using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.Loader;
using System.Text.Json;

static class Program
{
    static readonly JsonSerializerOptions JsonOptions = new() { WriteIndented = false };

    static int Main(string[] args)
    {
        if (args.Length < 2)
        {
            WriteJson(new { ok = false, error = "Usage: SimioMcpBridge <action> <payload-json>" });
            return 2;
        }

        try
        {
            string action = args[0];
            using JsonDocument document = JsonDocument.Parse(args[1]);
            JsonElement payload = document.RootElement.Clone();
            object result = action switch
            {
                "probe" => Probe(payload),
                "run-plan" => RunPlan(payload),
                "run-risk-analysis" => RunRiskAnalysis(payload),
                "run-experiment" => RunExperiment(payload),
                "probe-user-extensions" => ProbeUserExtensions(payload),
                "probe-structure-api" => ProbeStructureApi(payload),
                "probe-process-calendar-api" => ProbeProcessCalendarApi(payload),
                "probe-object-process-api" => ProbeObjectProcessApi(payload),
                "probe-object-property-write-api" => ProbeObjectPropertyWriteApi(payload),
                "apply-controlled-assignment-update" => ApplyControlledAssignmentUpdate(payload),
                "modify-structure" => ModifyStructure(payload),
                _ => new { ok = false, action, error = "Unknown action." }
            };
            WriteJson(result);
            return 0;
        }
        catch (Exception ex)
        {
            WriteJson(new { ok = false, error = ex.Message, type = ex.GetType().FullName, stack = ex.ToString() });
            return 1;
        }
    }

    static object Probe(JsonElement payload)
    {
        string install = FindSimioInstall(GetString(payload, "simio_install_path"));
        Assembly[] assemblies = LoadSimioAssemblies(install);
        var methods = FindStaticMethods(assemblies, ["LoadProject", "OpenProject", "Load", "SaveProject", "Save"])
            .Select(m => new { type = m.DeclaringType?.FullName, name = m.Name, signature = m.ToString() })
            .ToArray();
        var projectTypes = assemblies
            .SelectMany(GetTypesSafely)
            .Where(t => t.FullName?.Contains("Project", StringComparison.OrdinalIgnoreCase) == true)
            .Take(120)
            .Select(t => t.FullName)
            .ToArray();
        return new
        {
            ok = true,
            action = "probe",
            simio_install_path = install,
            runtime = Environment.Version.ToString(),
            project_types = projectTypes,
            candidate_factory_methods = methods
        };
    }

    static object ProbeUserExtensions(JsonElement payload)
    {
        string install = FindSimioInstall(GetString(payload, "simio_install_path"));
        Assembly[] simioAssemblies = LoadSimioAssemblies(install);
        var warnings = new List<string>();
        var loadResults = new List<object>();
        var extensionAssemblies = new List<Assembly>();

        string[] interfaceNames =
        [
            "SimioAPI.Extensions.IStepDefinition",
            "SimioAPI.Extensions.IElementDefinition",
            "SimioAPI.Extensions.ISelectionRuleDefinition",
            "SimioAPI.Extensions.IDesignAddIn",
            "SimioAPI.Extensions.IExperimentationAddIn",
            "SimioAPI.Extensions.IExperimentationAddInDefinition",
            "SimioAPI.Extensions.IModelHelperAddIn"
        ];

        string[] candidatePaths = ReadStringArray(payload, "assembly_paths")
            .Concat(ExpandExtensionPaths(ReadStringArray(payload, "extension_paths")))
            .Distinct(StringComparer.OrdinalIgnoreCase)
            .ToArray();

        if (candidatePaths.Length == 0)
        {
            warnings.Add("No extension_paths or assembly_paths were provided; only Simio extension interface readiness is reported.");
        }

        foreach (string rawPath in candidatePaths)
        {
            string path = Path.GetFullPath(rawPath);
            if (!File.Exists(path))
            {
                loadResults.Add(new { path, status = "missing" });
                continue;
            }
            try
            {
                Assembly assembly = AssemblyLoadContext.Default.LoadFromAssemblyPath(path);
                extensionAssemblies.Add(assembly);
                loadResults.Add(new { path, status = "loaded", assembly_name = assembly.GetName().Name, assembly_full_name = assembly.FullName });
            }
            catch (Exception ex)
            {
                loadResults.Add(new { path, status = "failed", error = Unwrap(ex).Message });
            }
        }

        var interfaceReadiness = interfaceNames
            .Select(name => new
            {
                interface_name = name,
                available = simioAssemblies.SelectMany(GetTypesSafely).Any(type => type.FullName == name)
            })
            .ToArray();

        object[] detected = extensionAssemblies
            .SelectMany(GetTypesSafely)
            .Select(type => DescribeUserExtensionType(type, interfaceNames))
            .Where(item => item is not null)
            .Cast<object>()
            .ToArray();

        return new
        {
            ok = true,
            action = "probe-user-extensions",
            backend = "local_dotnet_helper",
            simio_install_path = install,
            runtime = Environment.Version.ToString(),
            simio_extension_interfaces = interfaceReadiness,
            loaded_assemblies = loadResults,
            detected_extensions = detected,
            warnings = warnings.ToArray(),
            conservative_interpretation = "Detected extension types are reflection evidence only. MCP may validate that an extension-backed fragment has a matching precompiled User Extension, but it does not generate arbitrary Simio internal Process/Step token-flow logic."
        };
    }

    static object RunPlan(JsonElement payload)
    {
        string install = FindSimioInstall(GetString(payload, "simio_install_path"));
        string modelPath = RequiredString(payload, "model_path");
        string? modelName = GetString(payload, "model_name");
        string? resultPath = GetString(payload, "result_model_path") ?? GetString(payload, "output_model_path");
        bool saveResult = GetBool(payload, "save_result_model");
        bool allowDesignErrors = GetBool(payload, "allow_design_errors");

        if (!File.Exists(modelPath))
        {
            return new { ok = false, action = "run-plan", error = "Model path does not exist.", model_path = modelPath };
        }

        Assembly[] assemblies = LoadSimioAssemblies(install);
        object? project = LoadProject(assemblies, modelPath, out string? loadSignature, out string? loadType, out string[] loadErrors);
        if (project is null)
        {
            return new
            {
                ok = false,
                action = "run-plan",
                error = "No compatible project load method succeeded.",
                load_errors = loadErrors,
                candidate_load_methods = FindStaticMethods(assemblies, ["LoadProject", "OpenProject", "Load"])
                    .Select(m => new { type = m.DeclaringType?.FullName, name = m.Name, signature = m.ToString() })
                    .ToArray()
            };
        }

        object? model = SelectModel(project, modelName, out object[] availableModels, out string selectionReason);
        if (model is null)
        {
            return new
            {
                ok = false,
                action = "run-plan",
                statuses = new { project_loaded = true, model_selected = false, plan_run_completed = false, result_saved = false },
                project_type = project.GetType().FullName,
                project_interfaces = project.GetType().GetInterfaces().Select(i => i.FullName).ToArray(),
                project_properties = project.GetType().GetProperties(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance).Select(p => p.Name).ToArray(),
                model_selection = new { available = availableModels, reason = selectionReason },
                error = "No model could be selected."
            };
        }

        object? plan = GetPropertyValue(model, "Plan");
        if (plan is null)
        {
            return new
            {
                ok = false,
                action = "run-plan",
                statuses = new { project_loaded = true, model_selected = true, plan_run_completed = false, result_saved = false },
                model_selection = new { available = availableModels, selected = GetName(model), reason = selectionReason },
                error = "Selected model does not expose a Plan property."
            };
        }

        bool runCompleted = InvokeRunPlan(plan, allowDesignErrors, out string? runSignature);
        bool resultSaved = false;
        string? saveSignature = null;
        if (runCompleted && saveResult && !string.IsNullOrWhiteSpace(resultPath))
        {
            Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(resultPath!))!);
            resultSaved = SaveProject(assemblies, project, resultPath!, out saveSignature);
        }

        return new
        {
            ok = runCompleted,
            action = "run-plan",
            backend = "local_dotnet_helper",
            simio_install_path = install,
            runtime = Environment.Version.ToString(),
            model_path = modelPath,
            result_model_path = resultPath,
            design_errors_allowed = allowDesignErrors,
            statuses = new
            {
                project_loaded = true,
                model_selected = true,
                plan_run_completed = runCompleted,
                result_saved = resultSaved
            },
            project_load_type = loadType,
            project_load_method = loadSignature,
            plan_run_method = runSignature,
            project_save_method = saveSignature,
            model_selection = new { available = availableModels, selected = GetName(model), reason = selectionReason },
            warnings = allowDesignErrors ? new[] { "Design-error tolerance was requested; treat this as diagnostic evidence only." } : Array.Empty<string>()
        };
    }

    static object RunRiskAnalysis(JsonElement payload)
    {
        object setup = LoadProjectAndSelectModel(payload, "run-risk-analysis", out Assembly[] assemblies, out object project, out object model, out object[] availableModels, out string selectionReason, out object? earlyReturn);
        if (earlyReturn is not null)
        {
            return earlyReturn;
        }

        string install = (string)setup.GetType().GetProperty("Install")!.GetValue(setup)!;
        string modelPath = (string)setup.GetType().GetProperty("ModelPath")!.GetValue(setup)!;
        string? resultPath = (string?)setup.GetType().GetProperty("ResultPath")!.GetValue(setup);
        bool saveResult = (bool)setup.GetType().GetProperty("SaveResult")!.GetValue(setup)!;
        string? loadSignature = (string?)setup.GetType().GetProperty("LoadSignature")!.GetValue(setup);
        string? loadType = (string?)setup.GetType().GetProperty("LoadType")!.GetValue(setup);

        object? plan = GetPropertyValue(model, "Plan");
        if (plan is null)
        {
            return new
            {
                ok = false,
                action = "run-risk-analysis",
                statuses = new { project_loaded = true, model_selected = true, risk_analysis_completed = false, result_saved = false },
                model_selection = new { available = availableModels, selected = GetName(model), reason = selectionReason },
                error = "Selected model does not expose a Plan property."
            };
        }

        bool completed = InvokeNoArg(plan, "RunRiskAnalysis", out string? riskSignature, out string? riskError);
        bool resultSaved = false;
        string? saveSignature = null;
        if (completed && saveResult && !string.IsNullOrWhiteSpace(resultPath))
        {
            Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(resultPath!))!);
            resultSaved = SaveProject(assemblies, project, resultPath!, out saveSignature);
        }

        return new
        {
            ok = completed,
            action = "run-risk-analysis",
            backend = "local_dotnet_helper",
            simio_install_path = install,
            runtime = Environment.Version.ToString(),
            model_path = modelPath,
            result_model_path = resultPath,
            statuses = new
            {
                project_loaded = true,
                model_selected = true,
                risk_analysis_completed = completed,
                result_saved = resultSaved
            },
            project_load_type = loadType,
            project_load_method = loadSignature,
            risk_analysis_method = riskSignature,
            project_save_method = saveSignature,
            model_selection = new { available = availableModels, selected = GetName(model), reason = selectionReason },
            warnings = completed ? Array.Empty<string>() : new[] { riskError ?? "RunRiskAnalysis method was not found or failed." }
        };
    }

    static object RunExperiment(JsonElement payload)
    {
        object setup = LoadProjectAndSelectModel(payload, "run-experiment", out Assembly[] assemblies, out object project, out object model, out object[] availableModels, out string selectionReason, out object? earlyReturn);
        if (earlyReturn is not null)
        {
            return earlyReturn;
        }

        string install = (string)setup.GetType().GetProperty("Install")!.GetValue(setup)!;
        string modelPath = (string)setup.GetType().GetProperty("ModelPath")!.GetValue(setup)!;
        string? resultPath = (string?)setup.GetType().GetProperty("ResultPath")!.GetValue(setup);
        bool saveResult = (bool)setup.GetType().GetProperty("SaveResult")!.GetValue(setup)!;
        string? loadSignature = (string?)setup.GetType().GetProperty("LoadSignature")!.GetValue(setup);
        string? loadType = (string?)setup.GetType().GetProperty("LoadType")!.GetValue(setup);
        string? experimentName = GetString(payload, "experiment_name");

        object? experiment = SelectExperiment(project, model, experimentName, out object[] availableExperiments, out string experimentReason);
        if (experiment is null)
        {
            return new
            {
                ok = false,
                action = "run-experiment",
                statuses = new { project_loaded = true, model_selected = true, experiment_selected = false, experiment_run_completed = false, result_saved = false },
                model_selection = new { available = availableModels, selected = GetName(model), reason = selectionReason },
                experiment_selection = new { available = availableExperiments, reason = experimentReason },
                error = "No experiment could be selected."
            };
        }

        bool completed = InvokeNoArg(experiment, "Run", out string? runSignature, out string? runError);
        bool resultSaved = false;
        string? saveSignature = null;
        if (completed && saveResult && !string.IsNullOrWhiteSpace(resultPath))
        {
            Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(resultPath!))!);
            resultSaved = SaveProject(assemblies, project, resultPath!, out saveSignature);
        }

        return new
        {
            ok = completed,
            action = "run-experiment",
            backend = "local_dotnet_helper",
            simio_install_path = install,
            runtime = Environment.Version.ToString(),
            model_path = modelPath,
            result_model_path = resultPath,
            statuses = new
            {
                project_loaded = true,
                model_selected = true,
                experiment_selected = true,
                experiment_run_completed = completed,
                result_saved = resultSaved
            },
            project_load_type = loadType,
            project_load_method = loadSignature,
            experiment_run_method = runSignature,
            project_save_method = saveSignature,
            model_selection = new { available = availableModels, selected = GetName(model), reason = selectionReason },
            experiment_selection = new { available = availableExperiments, selected = GetName(experiment), reason = experimentReason },
            warnings = completed ? Array.Empty<string>() : new[] { runError ?? "Experiment Run method was not found or failed." }
        };
    }

    static object ProbeStructureApi(JsonElement payload)
    {
        object setup = LoadProjectAndSelectModel(payload, "probe-structure-api", out Assembly[] assemblies, out object project, out object model, out object[] availableModels, out string selectionReason, out object? earlyReturn);
        if (earlyReturn is not null)
        {
            return earlyReturn;
        }

        string install = (string)setup.GetType().GetProperty("Install")!.GetValue(setup)!;
        string modelPath = (string)setup.GetType().GetProperty("ModelPath")!.GetValue(setup)!;
        var modelProperties = model.GetType()
            .GetProperties(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
            .Select(p =>
            {
                string? valueType = null;
                int? count = null;
                string[] methods = Array.Empty<string>();
                try
                {
                    object? value = p.GetValue(model);
                    if (value is not null)
                    {
                        valueType = value.GetType().FullName;
                        object? countValue = GetPropertyValue(value, "Count");
                        if (countValue is not null)
                        {
                            count = Convert.ToInt32(countValue);
                        }
                        methods = value.GetType()
                            .GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
                            .Where(m => m.Name.Contains("Create", StringComparison.OrdinalIgnoreCase) ||
                                        m.Name.Contains("Add", StringComparison.OrdinalIgnoreCase) ||
                                        m.Name.Contains("Link", StringComparison.OrdinalIgnoreCase) ||
                                        m.Name.Contains("Object", StringComparison.OrdinalIgnoreCase) ||
                                        m.Name.Contains("Node", StringComparison.OrdinalIgnoreCase))
                            .Select(m => m.ToString() ?? m.Name)
                            .Distinct()
                            .Take(40)
                            .ToArray();
                    }
                }
                catch
                {
                }
                return new
                {
                    name = p.Name,
                    property_type = p.PropertyType.FullName,
                    value_type = valueType,
                    count,
                    methods
                };
            })
            .Where(p => (p.name?.Contains("Object", StringComparison.OrdinalIgnoreCase) == true) ||
                        (p.name?.Contains("Facility", StringComparison.OrdinalIgnoreCase) == true) ||
                        (p.name?.Contains("Node", StringComparison.OrdinalIgnoreCase) == true) ||
                        (p.name?.Contains("Link", StringComparison.OrdinalIgnoreCase) == true) ||
                        (p.value_type?.Contains("Object", StringComparison.OrdinalIgnoreCase) == true) ||
                        (p.value_type?.Contains("Facility", StringComparison.OrdinalIgnoreCase) == true) ||
                        (p.value_type?.Contains("Node", StringComparison.OrdinalIgnoreCase) == true) ||
                        (p.value_type?.Contains("Link", StringComparison.OrdinalIgnoreCase) == true))
            .ToArray();

        var apiTypes = assemblies
            .SelectMany(GetTypesSafely)
            .Where(t => (t.FullName?.Contains("IntelligentObject", StringComparison.OrdinalIgnoreCase) == true) ||
                        (t.FullName?.Contains("FacilityLocation", StringComparison.OrdinalIgnoreCase) == true) ||
                        (t.FullName?.Contains("Facility", StringComparison.OrdinalIgnoreCase) == true) ||
                        (t.FullName?.Contains("Node", StringComparison.OrdinalIgnoreCase) == true) ||
                        (t.FullName?.Contains("Link", StringComparison.OrdinalIgnoreCase) == true))
            .OrderBy(t => t.FullName)
            .Take(200)
            .Select(t => new
            {
                type = t.FullName,
                interfaces = t.GetInterfaces().Select(i => i.FullName).Take(8).ToArray(),
                properties = t.GetProperties(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance | BindingFlags.Static).Select(p => p.Name).Take(30).ToArray(),
                methods = t.GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance | BindingFlags.Static)
                    .Where(m => m.Name.Contains("Create", StringComparison.OrdinalIgnoreCase) ||
                                m.Name.Contains("Add", StringComparison.OrdinalIgnoreCase) ||
                                m.Name.Contains("Link", StringComparison.OrdinalIgnoreCase) ||
                                m.Name.Contains("Object", StringComparison.OrdinalIgnoreCase) ||
                                m.Name.Contains("Node", StringComparison.OrdinalIgnoreCase) ||
                                m.Name.Contains("Location", StringComparison.OrdinalIgnoreCase))
                    .Select(m => m.ToString() ?? m.Name)
                    .Distinct()
                    .Take(40)
                    .ToArray()
            })
            .ToArray();

        return new
        {
            ok = true,
            action = "probe-structure-api",
            backend = "local_dotnet_helper",
            simio_install_path = install,
            model_path = modelPath,
            model_selection = new { available = availableModels, selected = GetName(model), reason = selectionReason },
            model_type = model.GetType().FullName,
            model_properties = modelProperties,
            api_types = apiTypes
        };
    }

    static object ProbeProcessCalendarApi(JsonElement payload)
    {
        string install = FindSimioInstall(GetString(payload, "simio_install_path"));
        Assembly[] assemblies = LoadSimioAssemblies(install);
        string? modelPath = GetString(payload, "model_path");
        string? modelName = GetString(payload, "model_name");
        int maxTypeCandidates = GetInt(payload, "max_type_candidates", 40);
        int maxMethodCandidates = GetInt(payload, "max_method_candidates", 80);
        var warnings = new List<string>();

        object? project = null;
        object? model = null;
        object[] availableModels = Array.Empty<object>();
        string? selectionReason = null;
        string? loadSignature = null;
        string? loadType = null;
        string[] loadErrors = Array.Empty<string>();

        if (!string.IsNullOrWhiteSpace(modelPath))
        {
            if (!File.Exists(modelPath))
            {
                warnings.Add("Model path does not exist; returning assembly-level API candidates only.");
            }
            else
            {
                project = LoadProject(assemblies, modelPath, out loadSignature, out loadType, out loadErrors);
                if (project is null)
                {
                    warnings.Add("Model could not be loaded; returning assembly-level API candidates only.");
                }
                else
                {
                    model = SelectModel(project, modelName, out availableModels, out string reason);
                    selectionReason = reason;
                    if (model is null)
                    {
                        warnings.Add("No model could be selected; returning project and assembly API candidates.");
                    }
                }
            }
        }

        string[] processKeywords =
        [
            "Process", "AddOn", "AddOnProcess", "Step", "StateAssignment", "Assignment",
            "Execute", "Decide", "Search", "AddRow", "Token", "Event"
        ];
        string[] calendarKeywords =
        [
            "Calendar", "Schedule", "WorkSchedule", "DayPattern", "WorkPeriod",
            "Exception", "Shift", "Break", "Availability"
        ];

        var processTypes = DescribeApiTypes(assemblies, processKeywords, maxTypeCandidates);
        var calendarTypes = DescribeApiTypes(assemblies, calendarKeywords, maxTypeCandidates);
        var processMethods = FindApiMethods(assemblies, processKeywords, ["Create", "Add", "Insert", "Remove", "Delete", "Set", "Attach", "Assign"], maxMethodCandidates);
        var calendarMethods = FindApiMethods(assemblies, calendarKeywords, ["Create", "Add", "Insert", "Remove", "Delete", "Set", "Calendar", "Schedule"], maxMethodCandidates);

        var projectProperties = project is null ? Array.Empty<object>() : DescribeObjectProperties(project, processKeywords.Concat(calendarKeywords).ToArray(), 160);
        var modelProperties = model is null ? Array.Empty<object>() : DescribeObjectProperties(model, processKeywords.Concat(calendarKeywords).ToArray(), 160);
        var modelProcessProperties = model is null ? Array.Empty<object>() : DescribeObjectProperties(model, processKeywords, 120);
        var modelCalendarProperties = model is null ? Array.Empty<object>() : DescribeObjectProperties(model, calendarKeywords, 120);

        bool hasProcessCollection = modelProcessProperties.Any(HasCollectionShape) || projectProperties.Any(p => PropertyNameContains(p, processKeywords) && HasCollectionShape(p));
        bool hasCalendarCollection = modelCalendarProperties.Any(HasCollectionShape) || projectProperties.Any(p => PropertyNameContains(p, calendarKeywords) && HasCollectionShape(p));

        return new
        {
            ok = true,
            action = "probe-process-calendar-api",
            backend = "local_dotnet_helper",
            simio_install_path = install,
            runtime = Environment.Version.ToString(),
            model_path = modelPath,
            project_loaded = project is not null,
            model_selected = model is not null,
            project_load_type = loadType,
            project_load_method = loadSignature,
            load_errors = loadErrors.Take(20).ToArray(),
            api_candidate_limits = new { max_type_candidates = maxTypeCandidates, max_method_candidates = maxMethodCandidates },
            model_selection = new { available = availableModels, selected = model is null ? null : GetName(model), reason = selectionReason },
            capability_summary = new
            {
                process = new
                {
                    can_inspect_model_process_surfaces = modelProcessProperties.Length > 0,
                    has_process_collection_candidate = hasProcessCollection,
                    create_or_add_method_candidates = processMethods.Count(m => MethodNameContains(m, ["Create", "Add", "Insert"])),
                    attach_or_assign_method_candidates = processMethods.Count(m => MethodNameContains(m, ["Attach", "Assign", "Set"])),
                    delete_or_remove_method_candidates = processMethods.Count(m => MethodNameContains(m, ["Delete", "Remove"]))
                },
                calendar = new
                {
                    can_inspect_model_calendar_surfaces = modelCalendarProperties.Length > 0,
                    has_calendar_collection_candidate = hasCalendarCollection,
                    create_or_add_method_candidates = calendarMethods.Count(m => MethodNameContains(m, ["Create", "Add", "Insert"])),
                    set_or_update_method_candidates = calendarMethods.Count(m => MethodNameContains(m, ["Set", "Calendar", "Schedule"])),
                    delete_or_remove_method_candidates = calendarMethods.Count(m => MethodNameContains(m, ["Delete", "Remove"]))
                }
            },
            project_properties = projectProperties,
            model_properties = modelProperties,
            model_process_properties = modelProcessProperties,
            model_calendar_properties = modelCalendarProperties,
            process_api_types = processTypes,
            calendar_api_types = calendarTypes,
            process_method_candidates = processMethods,
            calendar_method_candidates = calendarMethods,
            warnings = warnings.ToArray(),
            conservative_interpretation = "Candidates are reflection evidence only. Editing should be implemented only for stable official API surfaces that can save, reload, run headless without design-error tolerance, and pass Desktop-readiness gates."
        };
    }

    static object[] DescribeApiTypes(Assembly[] assemblies, string[] keywords, int limit)
    {
        return assemblies
            .SelectMany(GetTypesSafely)
            .Where(t => ContainsAny(t.FullName ?? t.Name, keywords))
            .OrderBy(t => t.FullName)
            .Take(limit)
            .Select(t => new
            {
                type = t.FullName,
                assembly = t.Assembly.GetName().Name,
                interfaces = t.GetInterfaces().Select(i => i.FullName).Where(n => n is not null).Take(12).ToArray(),
                properties = t.GetProperties(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance | BindingFlags.Static)
                    .Select(p => new { name = p.Name, type = p.PropertyType.FullName, can_read = p.CanRead, can_write = p.CanWrite })
                    .Take(40)
                    .ToArray(),
                methods = t.GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance | BindingFlags.Static)
                    .Where(m => ContainsAny(m.Name, ["Create", "Add", "Insert", "Remove", "Delete", "Set", "Attach", "Assign", "Run"]))
                    .Select(SafeMethodSignature)
                    .Distinct()
                    .Take(50)
                    .ToArray()
            })
            .Cast<object>()
            .ToArray();
    }

    static IEnumerable<string> ExpandExtensionPaths(string[] rawPaths)
    {
        foreach (string rawPath in rawPaths)
        {
            string path = Path.GetFullPath(rawPath);
            if (Directory.Exists(path))
            {
                foreach (string file in Directory.GetFiles(path, "*.dll", SearchOption.TopDirectoryOnly))
                {
                    yield return file;
                }
            }
            else
            {
                yield return path;
            }
        }
    }

    static object? DescribeUserExtensionType(Type type, string[] interfaceNames)
    {
        string[] implemented = type.GetInterfaces()
            .Select(i => i.FullName)
            .Where(name => name is not null && interfaceNames.Contains(name))
            .Cast<string>()
            .ToArray();
        if (implemented.Length == 0)
        {
            return null;
        }

        object? instance = null;
        string? instantiationError = null;
        try
        {
            ConstructorInfo? constructor = type.GetConstructor(Type.EmptyTypes);
            if (constructor is not null && !type.IsAbstract)
            {
                instance = constructor.Invoke([]);
            }
            else
            {
                instantiationError = "No public zero-argument constructor was found.";
            }
        }
        catch (Exception ex)
        {
            instantiationError = Unwrap(ex).Message;
        }

        return new
        {
            type = type.FullName,
            assembly_name = type.Assembly.GetName().Name,
            assembly_full_name = type.Assembly.FullName,
            interfaces = implemented,
            name = instance is null ? null : GetPropertyValue(instance, "Name")?.ToString(),
            description = instance is null ? null : GetPropertyValue(instance, "Description")?.ToString(),
            unique_id = instance is null ? null : GetPropertyValue(instance, "UniqueID")?.ToString(),
            instantiation_status = instance is null ? "not_instantiated" : "instantiated",
            instantiation_error = instantiationError,
            public_properties = type.GetProperties(BindingFlags.Public | BindingFlags.Instance)
                .Select(p => new { name = p.Name, type = p.PropertyType.FullName, can_read = p.CanRead, can_write = p.CanWrite })
                .Take(40)
                .ToArray()
        };
    }

    static object[] FindApiMethods(Assembly[] assemblies, string[] subjectKeywords, string[] methodKeywords, int limit)
    {
        return assemblies
            .SelectMany(GetTypesSafely)
            .SelectMany(t => t.GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance | BindingFlags.Static))
            .Where(m =>
                ContainsAny(m.Name, methodKeywords) &&
                (ContainsAny(m.Name, subjectKeywords) ||
                 ContainsAny(m.DeclaringType?.FullName ?? "", subjectKeywords) ||
                 GetParametersSafely(m).Any(p => ContainsAny(GetParameterTypeNameSafely(p), subjectKeywords)) ||
                 ContainsAny(GetReturnTypeNameSafely(m), subjectKeywords)))
            .OrderBy(m => m.DeclaringType?.FullName)
            .ThenBy(m => m.Name)
            .Take(limit)
            .Select(m => new
            {
                type = m.DeclaringType?.FullName,
                name = m.Name,
                is_static = m.IsStatic,
                return_type = GetReturnTypeNameSafely(m),
                parameters = GetParametersSafely(m).Select(p => new { name = p.Name, type = GetParameterTypeNameSafely(p) }).ToArray(),
                signature = SafeMethodSignature(m)
            })
            .Cast<object>()
            .ToArray();
    }

    static object[] DescribeObjectProperties(object owner, string[] keywords, int limit)
    {
        return owner.GetType()
            .GetProperties(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
            .Where(p => ContainsAny(p.Name, keywords) || ContainsAny(p.PropertyType.FullName ?? p.PropertyType.Name, keywords))
            .Take(limit)
            .Select(p =>
            {
                string? valueType = null;
                int? count = null;
                string[] itemNames = Array.Empty<string>();
                string[] methods = Array.Empty<string>();
                string? readError = null;
                try
                {
                    object? value = p.GetValue(owner);
                    if (value is not null)
                    {
                        valueType = value.GetType().FullName;
                        object? countValue = GetPropertyValue(value, "Count");
                        if (countValue is not null)
                        {
                            count = Convert.ToInt32(countValue);
                        }
                        itemNames = EnumerateSimioCollection(value)
                            .Select(item => GetName(item) ?? item.GetType().Name)
                            .Take(25)
                            .ToArray();
                        methods = value.GetType()
                            .GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
                            .Where(m => ContainsAny(m.Name, ["Create", "Add", "Insert", "Remove", "Delete", "Set", "Attach", "Assign"]))
                            .Select(SafeMethodSignature)
                            .Distinct()
                            .Take(50)
                            .ToArray();
                    }
                }
                catch (Exception ex)
                {
                    readError = Unwrap(ex).Message;
                }
                return new
                {
                    name = p.Name,
                    property_type = p.PropertyType.FullName,
                    can_read = p.CanRead,
                    can_write = p.CanWrite,
                    value_type = valueType,
                    count,
                    item_names = itemNames,
                    methods,
                    read_error = readError
                };
            })
            .Cast<object>()
            .ToArray();
    }

    static object ProbeObjectProcessApi(JsonElement payload)
    {
        object setup = LoadProjectAndSelectModel(payload, "probe-object-process-api", out Assembly[] assemblies, out object project, out object model, out object[] availableModels, out string selectionReason, out object? earlyReturn);
        if (earlyReturn is not null)
        {
            return earlyReturn;
        }

        string install = (string)setup.GetType().GetProperty("Install")!.GetValue(setup)!;
        string modelPath = (string)setup.GetType().GetProperty("ModelPath")!.GetValue(setup)!;
        int maxObjects = GetInt(payload, "max_objects", 20);
        int maxPropertiesPerObject = GetInt(payload, "max_properties_per_object", 80);
        int maxCollectionItems = GetInt(payload, "max_collection_items", 30);
        int maxMethodsPerObject = GetInt(payload, "max_methods_per_object", 40);

        string[] hookKeywords =
        [
            "Process", "AddOn", "Add-On", "StateAssignment", "State Assignment", "Assignment",
            "Before", "After", "Entered", "Exited", "Entering", "Exiting", "Processing",
            "Processed", "Created", "Destroyed", "CapacityChanged", "RunInitialized",
            "Step", "Execute", "Event", "Trigger", "Token", "Logic", "ActionType", "Action"
        ];
        string[] collectionNames =
        [
            "Properties", "PropertyDefinitions", "States", "StateDefinitions", "Events",
            "EventDefinitions", "Processes", "ProcessDefinitions", "AddOnProcesses",
            "Assignments", "StateAssignments", "Elements", "ObjectDefinitions"
        ];

        object? intelligentObjects = GetPropertyValue(model, "IntelligentObjects");
        intelligentObjects ??= GetPropertyValue(GetPropertyValue(model, "Facility") ?? model, "IntelligentObjects");
        object[] sampledObjects = intelligentObjects is null
            ? Array.Empty<object>()
            : EnumerateSimioCollection(intelligentObjects).Take(maxObjects).ToArray();
        int? intelligentObjectCount = TryGetCount(intelligentObjects);

        var objectSurfaces = sampledObjects
            .Select(obj => DescribeObjectProcessSurface(obj, hookKeywords, collectionNames, maxPropertiesPerObject, maxCollectionItems, maxMethodsPerObject))
            .ToArray();
        var modelSurface = DescribeObjectProcessSurface(model, hookKeywords, collectionNames, maxPropertiesPerObject, maxCollectionItems, maxMethodsPerObject);
        var intelligentObjectsMethods = intelligentObjects is null
            ? Array.Empty<object>()
            : DescribeInstanceMethods(intelligentObjects, hookKeywords, ["Create", "Add", "Insert", "Remove", "Delete", "Set", "Attach", "Assign"], maxMethodsPerObject);

        object[] objectProcessProperties = objectSurfaces
            .SelectMany(row => GetObjectArrayProperty(row, "process_like_properties"))
            .ToArray();
        object[] objectProcessCollections = objectSurfaces
            .SelectMany(row => GetObjectArrayProperty(row, "process_like_collections"))
            .ToArray();
        object[] collectionItemCandidates = objectProcessCollections
            .SelectMany(row => GetObjectArrayProperty(row, "matching_items"))
            .ToArray();

        int addOnPropertyCandidates = objectProcessProperties.Count(row => ContainsAnyAnonymous(row, "name", ["AddOn", "Add-On"]) || ContainsAnyAnonymous(row, "property_type", ["AddOn", "Add-On"]));
        int stateAssignmentCandidates = objectProcessProperties.Count(row => ContainsAnyAnonymous(row, "name", ["StateAssignment", "State Assignment", "Assignment"]) || ContainsAnyAnonymous(row, "property_type", ["StateAssignment", "Assignment"]));
        int addOnCollectionItemCandidates = collectionItemCandidates.Count(row => ContainsAnyAnonymous(row, "name", ["AddOn", "Add-On"]));
        int stateAssignmentCollectionItemCandidates = collectionItemCandidates.Count(row => ContainsAnyAnonymous(row, "name", ["StateAssignment", "State Assignment", "Assignment"]));
        int writableProcessProperties = objectProcessProperties.Count(row => GetAnonymousProperty(row, "can_write") is bool writable && writable);
        int collectionCreateCandidates = objectProcessCollections.Count(row => GetObjectArrayProperty(row, "methods").Any(method => ContainsAny(method.ToString() ?? "", ["Create", "Add", "Insert", "Set", "Assign"])));

        return new
        {
            ok = true,
            action = "probe-object-process-api",
            backend = "local_dotnet_helper",
            simio_install_path = install,
            runtime = Environment.Version.ToString(),
            model_path = modelPath,
            model_selection = new { available = availableModels, selected = GetName(model), reason = selectionReason },
            intelligent_objects = new
            {
                found = intelligentObjects is not null,
                type = intelligentObjects?.GetType().FullName,
                count = intelligentObjectCount,
                sampled = sampledObjects.Length,
                methods = intelligentObjectsMethods
            },
            capability_summary = new
            {
                can_inspect_intelligent_objects = intelligentObjects is not null,
                sampled_objects = sampledObjects.Length,
                objects_with_process_like_properties = objectSurfaces.Count(row => GetObjectArrayProperty(row, "process_like_properties").Length > 0),
                objects_with_process_like_collections = objectSurfaces.Count(row => GetObjectArrayProperty(row, "process_like_collections").Length > 0),
                add_on_process_property_candidates = addOnPropertyCandidates,
                state_assignment_property_candidates = stateAssignmentCandidates,
                add_on_process_collection_item_candidates = addOnCollectionItemCandidates,
                state_assignment_collection_item_candidates = stateAssignmentCollectionItemCandidates,
                writable_process_like_properties = writableProcessProperties,
                collection_create_or_assign_method_candidates = collectionCreateCandidates,
                interpretation = "Read-only instance probe. A candidate is editable only after a write-save-reload-run validation proves the official API surface preserves Desktop-valid semantics."
            },
            candidate_inventory = new
            {
                direct_property_names = SummarizeAnonymousNames(objectProcessProperties, 80),
                collection_item_names = SummarizeAnonymousNames(collectionItemCandidates, 160)
            },
            model_surface = modelSurface,
            object_surfaces = objectSurfaces,
            conservative_interpretation = "This probe identifies object-level process, add-on process, state assignment, and trigger-like surfaces. It does not mutate the model and does not claim deep Process editing support until a derived model can be saved, reloaded, run without design-error tolerance, and inspected in Desktop-readiness gates."
        };
    }

    static object DescribeObjectProcessSurface(object target, string[] keywords, string[] collectionNames, int maxProperties, int maxCollectionItems, int maxMethods)
    {
        return new
        {
            name = GetName(target),
            type = target.GetType().FullName,
            interfaces = target.GetType().GetInterfaces().Select(i => i.FullName).Where(n => n is not null).ToArray(),
            process_like_properties = DescribeInstanceProperties(target, keywords, maxProperties),
            process_like_collections = DescribeNamedCollections(target, collectionNames, keywords, maxCollectionItems),
            process_like_methods = DescribeInstanceMethods(target, keywords, ["Create", "Add", "Insert", "Remove", "Delete", "Set", "Attach", "Assign", "Execute", "Subscribe"], maxMethods)
        };
    }

    static object[] DescribeInstanceProperties(object owner, string[] keywords, int limit)
    {
        return owner.GetType()
            .GetProperties(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
            .Where(p => ContainsAny(p.Name, keywords) || ContainsAny(p.PropertyType.FullName ?? p.PropertyType.Name, keywords))
            .Take(limit)
            .Select(p => DescribePropertyValue(owner, p, keywords))
            .Cast<object>()
            .ToArray();
    }

    static object[] DescribeNamedCollections(object owner, string[] collectionNames, string[] itemKeywords, int maxItems)
    {
        var rows = new List<object>();
        foreach (PropertyInfo property in owner.GetType().GetProperties(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance))
        {
            if (!collectionNames.Any(name => string.Equals(name, property.Name, StringComparison.OrdinalIgnoreCase)) &&
                !collectionNames.Any(name => (property.PropertyType.FullName ?? property.PropertyType.Name).Contains(name, StringComparison.OrdinalIgnoreCase)))
            {
                continue;
            }

            object? value = null;
            string? readError = null;
            try
            {
                value = property.GetValue(owner);
            }
            catch (Exception ex)
            {
                readError = Unwrap(ex).Message;
            }

            object[] matchingItems = EnumerateSimioCollection(value)
                .Where(item =>
                    ContainsAny(GetName(item) ?? "", itemKeywords) ||
                    ContainsAny(item.GetType().FullName ?? item.GetType().Name, itemKeywords) ||
                    DescribeInstanceProperties(item, itemKeywords, 6).Length > 0)
                .Take(maxItems)
                .Select(item => new
                {
                    name = GetName(item),
                    type = item.GetType().FullName,
                    interfaces = item.GetType().GetInterfaces().Select(i => i.FullName).Where(n => n is not null).Take(12).ToArray(),
                    properties = DescribeInstanceProperties(item, itemKeywords, 12),
                    methods = DescribeInstanceMethods(item, itemKeywords, ["Create", "Add", "Insert", "Remove", "Delete", "Set", "Attach", "Assign", "Execute"], 12)
                })
                .Cast<object>()
                .ToArray();

            if (matchingItems.Length == 0 && readError is null)
            {
                continue;
            }

            rows.Add(new
            {
                name = property.Name,
                property_type = property.PropertyType.FullName,
                can_read = property.CanRead,
                can_write = property.CanWrite,
                value_type = value?.GetType().FullName,
                count = TryGetCount(value),
                matching_items = matchingItems,
                methods = value is null ? Array.Empty<string>() : value.GetType()
                    .GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
                    .Where(m => ContainsAny(m.Name, ["Create", "Add", "Insert", "Remove", "Delete", "Set", "Attach", "Assign"]))
                    .Select(SafeMethodSignature)
                    .Distinct()
                    .Take(30)
                    .ToArray(),
                read_error = readError
            });
        }
        return rows.ToArray();
    }

    static object DescribePropertyValue(object owner, PropertyInfo property, string[] keywords)
    {
        string? valueType = null;
        int? count = null;
        string[] itemNames = Array.Empty<string>();
        string[] methods = Array.Empty<string>();
        object[] matchingItems = Array.Empty<object>();
        string? readError = null;
        try
        {
            object? value = property.GetValue(owner);
            if (value is not null)
            {
                valueType = value.GetType().FullName;
                count = TryGetCount(value);
                itemNames = EnumerateSimioCollection(value)
                    .Select(item => GetName(item) ?? item.GetType().Name)
                    .Take(20)
                    .ToArray();
                matchingItems = EnumerateSimioCollection(value)
                    .Where(item => ContainsAny(GetName(item) ?? "", keywords) || ContainsAny(item.GetType().FullName ?? item.GetType().Name, keywords))
                    .Take(12)
                    .Select(item => new { name = GetName(item), type = item.GetType().FullName })
                    .Cast<object>()
                    .ToArray();
                methods = value.GetType()
                    .GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
                    .Where(m => ContainsAny(m.Name, ["Create", "Add", "Insert", "Remove", "Delete", "Set", "Attach", "Assign", "Execute"]))
                    .Select(SafeMethodSignature)
                    .Distinct()
                    .Take(30)
                    .ToArray();
            }
        }
        catch (Exception ex)
        {
            readError = Unwrap(ex).Message;
        }
        return new
        {
            name = property.Name,
            property_type = property.PropertyType.FullName,
            can_read = property.CanRead,
            can_write = property.CanWrite,
            value_type = valueType,
            count,
            item_names = itemNames,
            matching_items = matchingItems,
            methods,
            read_error = readError
        };
    }

    static object[] DescribeInstanceMethods(object owner, string[] subjectKeywords, string[] methodKeywords, int limit)
    {
        return owner.GetType()
            .GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
            .Where(m =>
                ContainsAny(m.Name, methodKeywords) &&
                (ContainsAny(m.Name, subjectKeywords) ||
                 GetParametersSafely(m).Any(p => ContainsAny(GetParameterTypeNameSafely(p), subjectKeywords)) ||
                 ContainsAny(GetReturnTypeNameSafely(m), subjectKeywords)))
            .OrderBy(m => m.Name)
            .Take(limit)
            .Select(m => new
            {
                name = m.Name,
                is_static = m.IsStatic,
                return_type = GetReturnTypeNameSafely(m),
                parameters = GetParametersSafely(m).Select(p => new { name = p.Name, type = GetParameterTypeNameSafely(p) }).ToArray(),
                signature = SafeMethodSignature(m)
            })
            .Cast<object>()
            .ToArray();
    }

    static object ProbeObjectPropertyWriteApi(JsonElement payload)
    {
        object setup = LoadProjectAndSelectModel(payload, "probe-object-property-write-api", out Assembly[] assemblies, out object project, out object model, out object[] availableModels, out string selectionReason, out object? earlyReturn);
        if (earlyReturn is not null)
        {
            return earlyReturn;
        }

        string install = (string)setup.GetType().GetProperty("Install")!.GetValue(setup)!;
        string modelPath = (string)setup.GetType().GetProperty("ModelPath")!.GetValue(setup)!;
        string? resultPath = (string?)setup.GetType().GetProperty("ResultPath")!.GetValue(setup);
        string propertyName = GetString(payload, "property_name") ?? "ProcessingTime";
        string value = GetString(payload, "value") ?? "1";
        string? objectName = GetString(payload, "object_name");
        int requestedObjectIndex = GetInt(payload, "object_index", -1);
        var warnings = new List<string>();
        var attempts = new List<object>();

        if (string.IsNullOrWhiteSpace(resultPath))
        {
            return new
            {
                ok = false,
                action = "probe-object-property-write-api",
                error = "output_model_path or result_model_path is required so the source model is not modified.",
                model_path = modelPath
            };
        }

        if (File.Exists(resultPath) && !GetBool(payload, "overwrite"))
        {
            return new
            {
                ok = false,
                action = "probe-object-property-write-api",
                error = "Output model already exists. Pass overwrite=true only for an allowed derived output path.",
                output_model_path = resultPath
            };
        }

        object? intelligentObjects = GetPropertyValue(model, "IntelligentObjects");
        intelligentObjects ??= GetPropertyValue(GetPropertyValue(model, "Facility") ?? model, "IntelligentObjects");
        if (intelligentObjects is null)
        {
            return new
            {
                ok = false,
                action = "probe-object-property-write-api",
                error = "Selected model does not expose IntelligentObjects.",
                model_selection = new { available = availableModels, selected = GetName(model), reason = selectionReason }
            };
        }

        var candidates = FindObjectPropertyTargets(intelligentObjects, propertyName).ToArray();
        var filtered = candidates.AsEnumerable();
        if (!string.IsNullOrWhiteSpace(objectName))
        {
            filtered = filtered.Where(candidate => string.Equals(candidate.OwnerName, objectName, StringComparison.Ordinal));
        }
        if (requestedObjectIndex >= 0)
        {
            filtered = filtered.Where(candidate => candidate.OwnerIndex == requestedObjectIndex);
        }
        var target = filtered.FirstOrDefault();
        if (target.Property is null)
        {
            return new
            {
                ok = false,
                action = "probe-object-property-write-api",
                error = "No matching object property was found.",
                property_name = propertyName,
                requested = new { object_name = objectName, object_index = requestedObjectIndex },
                candidates = candidates.Take(40).Select(candidate => new
                {
                    object_index = candidate.OwnerIndex,
                    object_name = candidate.OwnerName,
                    object_type = candidate.Owner.GetType().FullName,
                    property_name = GetName(candidate.Property),
                    property_type = candidate.Property.GetType().FullName
                }).ToArray()
            };
        }

        object before = DescribeSimioPropertyValue(target.Property);
        bool wrote = TryWriteSimioPropertyValue(target.Property, value, attempts, out string? writeSignature);
        object after = DescribeSimioPropertyValue(target.Property);

        bool saved = false;
        bool reloaded = false;
        object? afterReload = null;
        string? saveSignature = null;
        string[] reloadErrors = Array.Empty<string>();
        if (wrote)
        {
            Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(resultPath!))!);
            saved = SaveProject(assemblies, project, resultPath!, out saveSignature);
            if (!saved)
            {
                warnings.Add("Property write appeared to succeed, but project save failed.");
            }
            else
            {
                object? reloadedProject = LoadProject(assemblies, resultPath!, out _, out _, out reloadErrors);
                if (reloadedProject is not null)
                {
                    object? reloadedModel = SelectModel(reloadedProject, GetName(model), out _, out _);
                    object? reloadedObjects = reloadedModel is null ? null : GetPropertyValue(reloadedModel, "IntelligentObjects");
                    reloadedObjects ??= reloadedModel is null ? null : GetPropertyValue(GetPropertyValue(reloadedModel, "Facility") ?? reloadedModel, "IntelligentObjects");
                    object? reloadedProperty = FindObjectPropertyTargets(reloadedObjects, propertyName)
                        .FirstOrDefault(candidate => candidate.OwnerIndex == target.OwnerIndex).Property;
                    if (reloadedProperty is not null)
                    {
                        reloaded = true;
                        afterReload = DescribeSimioPropertyValue(reloadedProperty);
                    }
                    else
                    {
                        warnings.Add("Saved model reloaded, but the written property could not be found at the same object index.");
                    }
                }
            }
        }

        return new
        {
            ok = wrote && saved && reloaded,
            action = "probe-object-property-write-api",
            backend = "local_dotnet_helper",
            simio_install_path = install,
            model_path = modelPath,
            output_model_path = resultPath,
            model_selection = new { available = availableModels, selected = GetName(model), reason = selectionReason },
            target = new
            {
                object_index = target.OwnerIndex,
                object_name = target.OwnerName,
                object_type = target.Owner.GetType().FullName,
                property_name = GetName(target.Property),
                property_type = target.Property.GetType().FullName,
                requested_value = value
            },
            statuses = new
            {
                source_model_loaded = true,
                property_found = true,
                property_written = wrote,
                result_saved = saved,
                saved_model_reloaded = reloaded
            },
            before,
            after,
            after_reload = afterReload,
            write_method = writeSignature,
            project_save_method = saveSignature,
            reload_errors = reloadErrors,
            attempts,
            warnings,
            conservative_interpretation = "This is a derived-model write probe. It proves only that this property surface can be set, saved, and reloaded through the local API; Desktop-valid process semantics still require a separate run and Desktop-readiness validation."
        };
    }

    static object ApplyControlledAssignmentUpdate(JsonElement payload)
    {
        object setup = LoadProjectAndSelectModel(payload, "apply-controlled-assignment-update", out Assembly[] assemblies, out object project, out object model, out object[] availableModels, out string selectionReason, out object? earlyReturn);
        if (earlyReturn is not null)
        {
            return earlyReturn;
        }

        string install = (string)setup.GetType().GetProperty("Install")!.GetValue(setup)!;
        string modelPath = (string)setup.GetType().GetProperty("ModelPath")!.GetValue(setup)!;
        string? resultPath = (string?)setup.GetType().GetProperty("ResultPath")!.GetValue(setup);
        string propertyName = GetString(payload, "property_name") ?? "AssignmentsBeforeProcessing";
        string? objectName = GetString(payload, "object_name");
        int requestedObjectIndex = GetInt(payload, "object_index", -1);
        var warnings = new List<string>();
        var attempts = new List<object>();

        if (string.IsNullOrWhiteSpace(resultPath))
        {
            return new
            {
                ok = false,
                action = "apply-controlled-assignment-update",
                error = "output_model_path or result_model_path is required so the source model is not modified.",
                model_path = modelPath
            };
        }

        if (File.Exists(resultPath) && !GetBool(payload, "overwrite"))
        {
            return new
            {
                ok = false,
                action = "apply-controlled-assignment-update",
                error = "Output model already exists. Pass overwrite=true only for an allowed derived output path.",
                output_model_path = resultPath
            };
        }

        if (!payload.TryGetProperty("assignment", out JsonElement assignmentElement) || assignmentElement.ValueKind != JsonValueKind.Object)
        {
            return new
            {
                ok = false,
                action = "apply-controlled-assignment-update",
                error = "assignment object is required.",
                property_name = propertyName
            };
        }

        object? intelligentObjects = GetPropertyValue(model, "IntelligentObjects");
        intelligentObjects ??= GetPropertyValue(GetPropertyValue(model, "Facility") ?? model, "IntelligentObjects");
        if (intelligentObjects is null)
        {
            return new
            {
                ok = false,
                action = "apply-controlled-assignment-update",
                error = "Selected model does not expose IntelligentObjects.",
                model_selection = new { available = availableModels, selected = GetName(model), reason = selectionReason }
            };
        }

        var candidates = FindObjectPropertyTargets(intelligentObjects, propertyName).ToArray();
        var filtered = candidates.AsEnumerable();
        if (!string.IsNullOrWhiteSpace(objectName))
        {
            filtered = filtered.Where(candidate => string.Equals(candidate.OwnerName, objectName, StringComparison.Ordinal));
        }
        if (requestedObjectIndex >= 0)
        {
            filtered = filtered.Where(candidate => candidate.OwnerIndex == requestedObjectIndex);
        }
        var target = filtered.FirstOrDefault();
        if (target.Property is null)
        {
            return new
            {
                ok = false,
                action = "apply-controlled-assignment-update",
                error = "No matching assignment collection property was found.",
                property_name = propertyName,
                requested = new { object_name = objectName, object_index = requestedObjectIndex },
                candidates = candidates.Take(40).Select(candidate => new
                {
                    object_index = candidate.OwnerIndex,
                    object_name = candidate.OwnerName,
                    object_type = candidate.Owner.GetType().FullName,
                    property_name = GetName(candidate.Property),
                    property_type = candidate.Property.GetType().FullName
                }).ToArray()
            };
        }

        object before = DescribeRepeatingProperty(target.Property, 8);
        if (!IsRepeatingProperty(target.Property))
        {
            return new
            {
                ok = false,
                action = "apply-controlled-assignment-update",
                error = "Target property is not a Simio repeating property.",
                property_name = propertyName,
                property_type = target.Property.GetType().FullName,
                before
            };
        }

        object? addedRow = TryAddRepeatingPropertyRow(target.Property, attempts, out string? addSignature);
        if (addedRow is null)
        {
            return new
            {
                ok = false,
                action = "apply-controlled-assignment-update",
                error = "Could not add an assignment row through IRepeatingProperty.AddRow.",
                property_name = propertyName,
                target = DescribeAssignmentTarget(target, propertyName),
                before,
                attempts
            };
        }

        Dictionary<string, string> requestedAssignments = ReadStringMap(assignmentElement);
        string[] allowedFields = ReadStringArray(payload, "allowed_assignment_fields");
        Dictionary<string, string> fieldMap = ReadStringMap(payload, "assignment_field_map");
        if (allowedFields.Length == 0)
        {
            allowedFields = fieldMap.Values.Where(v => !string.IsNullOrWhiteSpace(v)).Distinct(StringComparer.Ordinal).ToArray();
        }

        var writeResults = new List<object>();
        bool allWritesSucceeded = requestedAssignments.Count > 0;
        foreach ((string inputField, string inputValue) in requestedAssignments)
        {
            string rowPropertyName = fieldMap.TryGetValue(inputField, out string? mapped) && !string.IsNullOrWhiteSpace(mapped)
                ? mapped
                : inputField;
            if (allowedFields.Length > 0 && !allowedFields.Contains(rowPropertyName, StringComparer.Ordinal))
            {
                allWritesSucceeded = false;
                writeResults.Add(new { input_field = inputField, row_property = rowPropertyName, status = "blocked", error = "Row property is not in allowed_assignment_fields." });
                continue;
            }

            object? rowProperty = FindNamedPropertyInCollection(addedRow, rowPropertyName);
            if (rowProperty is null)
            {
                allWritesSucceeded = false;
                writeResults.Add(new
                {
                    input_field = inputField,
                    row_property = rowPropertyName,
                    status = "not_found",
                    available_row_properties = EnumerateSimioCollection(addedRow).Select(item => GetName(item)).Where(name => !string.IsNullOrWhiteSpace(name)).Take(60).ToArray()
                });
                continue;
            }

            bool wrote = TryWriteSimioPropertyValue(rowProperty, inputValue, attempts, out string? writeSignature);
            allWritesSucceeded = allWritesSucceeded && wrote;
            writeResults.Add(new
            {
                input_field = inputField,
                row_property = rowPropertyName,
                value = inputValue,
                status = wrote ? "succeeded" : "failed",
                write_method = writeSignature,
                property_before_after = DescribeSimioPropertyValue(rowProperty)
            });
        }

        object after = DescribeRepeatingProperty(target.Property, 8);
        bool saved = false;
        bool reloaded = false;
        object? afterReload = null;
        string? saveSignature = null;
        string[] reloadErrors = Array.Empty<string>();
        if (allWritesSucceeded)
        {
            Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(resultPath!))!);
            saved = SaveProject(assemblies, project, resultPath!, out saveSignature);
            if (!saved)
            {
                warnings.Add("Assignment row write appeared to succeed, but project save failed.");
            }
            else
            {
                object? reloadedProject = LoadProject(assemblies, resultPath!, out _, out _, out reloadErrors);
                if (reloadedProject is not null)
                {
                    object? reloadedModel = SelectModel(reloadedProject, GetName(model), out _, out _);
                    object? reloadedObjects = reloadedModel is null ? null : GetPropertyValue(reloadedModel, "IntelligentObjects");
                    reloadedObjects ??= reloadedModel is null ? null : GetPropertyValue(GetPropertyValue(reloadedModel, "Facility") ?? reloadedModel, "IntelligentObjects");
                    object? reloadedProperty = FindObjectPropertyTargets(reloadedObjects, propertyName)
                        .FirstOrDefault(candidate => candidate.OwnerIndex == target.OwnerIndex).Property;
                    if (reloadedProperty is not null)
                    {
                        reloaded = true;
                        afterReload = DescribeRepeatingProperty(reloadedProperty, 8);
                    }
                    else
                    {
                        warnings.Add("Saved model reloaded, but the assignment collection could not be found at the same object index.");
                    }
                }
            }
        }

        return new
        {
            ok = allWritesSucceeded && saved && reloaded,
            action = "apply-controlled-assignment-update",
            backend = "local_dotnet_helper",
            simio_install_path = install,
            model_path = modelPath,
            output_model_path = resultPath,
            model_selection = new { available = availableModels, selected = GetName(model), reason = selectionReason },
            target = DescribeAssignmentTarget(target, propertyName),
            statuses = new
            {
                source_model_loaded = true,
                assignment_collection_found = true,
                row_added = addedRow is not null,
                row_values_written = allWritesSucceeded,
                result_saved = saved,
                saved_model_reloaded = reloaded
            },
            assignment = requestedAssignments,
            allowed_assignment_fields = allowedFields,
            assignment_field_map = fieldMap,
            before,
            after,
            after_reload = afterReload,
            add_row_method = addSignature,
            write_results = writeResults,
            project_save_method = saveSignature,
            reload_errors = reloadErrors,
            attempts,
            warnings,
            conservative_interpretation = "This derived-model update appends one row to a template-allowlisted Simio repeating Assignment property and sets only allowlisted row fields. It does not generate free-form Add-on Process logic or prove Desktop-valid semantics without separate validation."
        };
    }

    static object DescribeAssignmentTarget((object Owner, int OwnerIndex, string? OwnerName, object Property) target, string propertyName) => new
    {
        object_index = target.OwnerIndex,
        object_name = target.OwnerName,
        object_type = target.Owner.GetType().FullName,
        property_name = GetName(target.Property) ?? propertyName,
        property_type = target.Property.GetType().FullName
    };

    static bool IsRepeatingProperty(object property) =>
        property.GetType().GetInterfaces().Any(i => i.FullName == "SimioAPI.IRepeatingProperty") ||
        property.GetType().GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance).Any(m => m.Name == "AddRow" && GetParametersSafely(m).Length == 0);

    static object? TryAddRepeatingPropertyRow(object property, List<object> attempts, out string? signature)
    {
        foreach (MethodInfo method in property.GetType().GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
            .Where(m => m.Name == "AddRow" && GetParametersSafely(m).Length == 0))
        {
            try
            {
                object? row = method.Invoke(property, []);
                signature = SafeMethodSignature(method);
                attempts.Add(new { target = property.GetType().FullName, member = signature, status = "succeeded", row_type = row?.GetType().FullName });
                return row;
            }
            catch (Exception ex)
            {
                attempts.Add(new { target = property.GetType().FullName, member = SafeMethodSignature(method), status = "failed", error = Unwrap(ex).Message });
            }
        }
        signature = null;
        return null;
    }

    static object DescribeRepeatingProperty(object property, int maxRows)
    {
        object? rows = GetPropertyValue(property, "Rows");
        object[] rowDescriptions = EnumerateSimioCollection(rows)
            .Take(maxRows)
            .Select(row => new
            {
                type = row.GetType().FullName,
                properties = EnumerateSimioCollection(row)
                    .Select(item => new
                    {
                        name = GetName(item),
                        type = item.GetType().FullName,
                        simple_values = ReadSimpleMemberValues(item, ["Value", "Expression", "StringValue", "ObjectValue", "DefaultValue", "DisplayString", "UnitType", "Units", "IsDefault", "IsExpression"])
                    })
                    .Take(80)
                    .ToArray()
            })
            .Cast<object>()
            .ToArray();
        return new
        {
            name = GetName(property),
            type = property.GetType().FullName,
            interfaces = property.GetType().GetInterfaces().Select(i => i.FullName).Where(n => n is not null).Take(20).ToArray(),
            simple_values = ReadSimpleMemberValues(property, ["Value", "Expression", "StringValue", "ObjectValue", "DefaultValue", "DisplayString", "UnitType", "Units", "IsDefault", "IsExpression"]),
            rows = new
            {
                type = rows?.GetType().FullName,
                count = TryGetCount(rows),
                sample = rowDescriptions
            },
            row_methods = rows is null ? Array.Empty<string>() : rows.GetType()
                .GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
                .Where(m => ContainsAny(m.Name, ["Add", "Insert", "Remove", "Set"]))
                .Select(SafeMethodSignature)
                .Distinct()
                .Take(30)
                .ToArray()
        };
    }

    static object? FindNamedPropertyInCollection(object properties, string propertyName)
    {
        foreach (object property in EnumerateSimioCollection(properties))
        {
            if (string.Equals(GetName(property), propertyName, StringComparison.Ordinal))
            {
                return property;
            }
        }
        return null;
    }

    static IEnumerable<(object Owner, int OwnerIndex, string? OwnerName, object Property)> FindObjectPropertyTargets(object? intelligentObjects, string propertyName)
    {
        if (intelligentObjects is null)
        {
            yield break;
        }

        int index = 0;
        foreach (object owner in EnumerateSimioCollection(intelligentObjects))
        {
            object? properties = GetPropertyValue(owner, "Properties");
            foreach (object property in EnumerateSimioCollection(properties))
            {
                if (string.Equals(GetName(property), propertyName, StringComparison.Ordinal))
                {
                    yield return (owner, index, GetName(owner), property);
                }
            }
            index++;
        }
    }

    static object DescribeSimioPropertyValue(object property)
    {
        object? accessor = null;
        string? accessorError = null;
        try
        {
            MethodInfo? createAccessor = property.GetType()
                .GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
                .FirstOrDefault(m => m.Name == "CreateValueAccessor" && GetParametersSafely(m).Length == 0);
            accessor = createAccessor?.Invoke(property, []);
        }
        catch (Exception ex)
        {
            accessorError = Unwrap(ex).Message;
        }

        return new
        {
            name = GetName(property),
            type = property.GetType().FullName,
            interfaces = property.GetType().GetInterfaces().Select(i => i.FullName).Where(n => n is not null).Take(20).ToArray(),
            simple_values = ReadSimpleMemberValues(property, ["Value", "Expression", "StringValue", "ObjectValue", "DefaultValue", "DisplayString", "UnitType", "Units", "IsDefault", "IsExpression"]),
            accessor = accessor is null ? null : new
            {
                type = accessor.GetType().FullName,
                simple_values = ReadSimpleMemberValues(accessor, ["Value", "Expression", "StringValue", "ObjectValue", "DefaultValue", "DisplayString", "UnitType", "Units", "IsDefault", "IsExpression"]),
                writable_properties = accessor.GetType()
                    .GetProperties(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
                    .Where(p => p.CanWrite)
                    .Select(p => new { name = p.Name, type = p.PropertyType.FullName })
                    .Take(30)
                    .ToArray(),
                setter_methods = accessor.GetType()
                    .GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
                    .Where(m => ContainsAny(m.Name, ["Set", "Value", "Expression"]))
                    .Select(SafeMethodSignature)
                    .Distinct()
                    .Take(30)
                    .ToArray()
            },
            accessor_error = accessorError
        };
    }

    static object[] ReadSimpleMemberValues(object target, string[] names)
    {
        var rows = new List<object>();
        foreach (string name in names)
        {
            PropertyInfo? property = target.GetType().GetProperty(name, BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
            if (property is null || !property.CanRead)
            {
                continue;
            }
            try
            {
                object? value = property.GetValue(target);
                if (value is null || value is string || value.GetType().IsPrimitive || value is decimal || value is DateTime || value.GetType().IsEnum)
                {
                    rows.Add(new { name, type = property.PropertyType.FullName, value = value?.ToString() });
                }
                else
                {
                    rows.Add(new { name, type = property.PropertyType.FullName, value = value.ToString() });
                }
            }
            catch (Exception ex)
            {
                rows.Add(new { name, type = property.PropertyType.FullName, error = Unwrap(ex).Message });
            }
        }
        return rows.ToArray();
    }

    static bool TryWriteSimioPropertyValue(object property, string value, List<object> attempts, out string? signature)
    {
        if (TryWriteByWritableProperty(property, value, attempts, out signature))
        {
            return true;
        }
        if (TryWriteBySetterMethod(property, value, attempts, out signature))
        {
            return true;
        }

        foreach (MethodInfo method in property.GetType().GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance).Where(m => m.Name == "CreateValueAccessor" && GetParametersSafely(m).Length == 0))
        {
            object? accessor = null;
            try
            {
                accessor = method.Invoke(property, []);
                attempts.Add(new { target = "property", member = SafeMethodSignature(method), status = "created_accessor", accessor_type = accessor?.GetType().FullName });
            }
            catch (Exception ex)
            {
                attempts.Add(new { target = "property", member = SafeMethodSignature(method), status = "failed", error = Unwrap(ex).Message });
                continue;
            }

            if (accessor is not null && TryWriteByWritableProperty(accessor, value, attempts, out signature))
            {
                return true;
            }
            if (accessor is not null && TryWriteBySetterMethod(accessor, value, attempts, out signature))
            {
                return true;
            }
        }

        signature = null;
        return false;
    }

    static bool TryWriteByWritableProperty(object target, string value, List<object> attempts, out string? signature)
    {
        foreach (string propertyName in new[] { "Value", "Expression", "StringValue", "ObjectValue" })
        {
            PropertyInfo? property = target.GetType().GetProperty(propertyName, BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
            if (property is null || !property.CanWrite)
            {
                continue;
            }
            if (!TryConvertString(value, property.PropertyType, out object? converted, out string? convertError))
            {
                attempts.Add(new { target = target.GetType().FullName, member = propertyName, status = "skipped", error = convertError });
                continue;
            }
            try
            {
                property.SetValue(target, converted);
                signature = $"{target.GetType().FullName}.{property.Name}";
                attempts.Add(new { target = target.GetType().FullName, member = propertyName, status = "succeeded" });
                return true;
            }
            catch (Exception ex)
            {
                attempts.Add(new { target = target.GetType().FullName, member = propertyName, status = "failed", error = Unwrap(ex).Message });
            }
        }
        signature = null;
        return false;
    }

    static bool TryWriteBySetterMethod(object target, string value, List<object> attempts, out string? signature)
    {
        foreach (MethodInfo method in target.GetType().GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
            .Where(m => ContainsAny(m.Name, ["SetValue", "SetExpression", "SetString", "SetObjectValue", "Set"]) && GetParametersSafely(m).Length == 1))
        {
            ParameterInfo parameter = GetParametersSafely(method)[0];
            if (!TryConvertString(value, parameter.ParameterType, out object? converted, out string? convertError))
            {
                attempts.Add(new { target = target.GetType().FullName, member = SafeMethodSignature(method), status = "skipped", error = convertError });
                continue;
            }
            try
            {
                method.Invoke(target, [converted]);
                signature = SafeMethodSignature(method);
                attempts.Add(new { target = target.GetType().FullName, member = signature, status = "succeeded" });
                return true;
            }
            catch (Exception ex)
            {
                attempts.Add(new { target = target.GetType().FullName, member = SafeMethodSignature(method), status = "failed", error = Unwrap(ex).Message });
            }
        }
        signature = null;
        return false;
    }

    static bool TryConvertString(string value, Type targetType, out object? converted, out string? error)
    {
        Type effectiveType = Nullable.GetUnderlyingType(targetType) ?? targetType;
        try
        {
            if (effectiveType == typeof(string) || effectiveType == typeof(object))
            {
                converted = value;
                error = null;
                return true;
            }
            if (effectiveType == typeof(int))
            {
                converted = int.Parse(value);
                error = null;
                return true;
            }
            if (effectiveType == typeof(double))
            {
                converted = double.Parse(value);
                error = null;
                return true;
            }
            if (effectiveType == typeof(bool))
            {
                converted = bool.Parse(value);
                error = null;
                return true;
            }
            if (effectiveType.IsEnum)
            {
                converted = Enum.Parse(effectiveType, value);
                error = null;
                return true;
            }
        }
        catch (Exception ex)
        {
            converted = null;
            error = Unwrap(ex).Message;
            return false;
        }

        converted = null;
        error = $"Cannot convert string to {targetType.FullName}.";
        return false;
    }

    static bool ContainsAny(string text, string[] keywords) =>
        keywords.Any(keyword => text.Contains(keyword, StringComparison.OrdinalIgnoreCase));

    static bool HasCollectionShape(object row)
    {
        object? count = GetAnonymousProperty(row, "count");
        object? methods = GetAnonymousProperty(row, "methods");
        return count is not null || (methods is Array array && array.Length > 0);
    }

    static bool PropertyNameContains(object row, string[] keywords)
    {
        object? name = GetAnonymousProperty(row, "name");
        return name is not null && ContainsAny(name.ToString() ?? "", keywords);
    }

    static bool MethodNameContains(object row, string[] keywords)
    {
        object? name = GetAnonymousProperty(row, "name");
        return name is not null && ContainsAny(name.ToString() ?? "", keywords);
    }

    static object? GetAnonymousProperty(object row, string propertyName) =>
        row.GetType().GetProperty(propertyName)?.GetValue(row);

    static object[] GetObjectArrayProperty(object row, string propertyName)
    {
        object? value = GetAnonymousProperty(row, propertyName);
        if (value is object[] objectArray)
        {
            return objectArray;
        }
        if (value is Array array)
        {
            return array.Cast<object>().ToArray();
        }
        return Array.Empty<object>();
    }

    static bool ContainsAnyAnonymous(object row, string propertyName, string[] keywords)
    {
        object? value = GetAnonymousProperty(row, propertyName);
        return value is not null && ContainsAny(value.ToString() ?? "", keywords);
    }

    static object[] SummarizeAnonymousNames(object[] rows, int limit)
    {
        return rows
            .Select(row => new
            {
                name = GetAnonymousProperty(row, "name")?.ToString(),
                type = GetAnonymousProperty(row, "type")?.ToString() ?? GetAnonymousProperty(row, "property_type")?.ToString()
            })
            .Where(row => !string.IsNullOrWhiteSpace(row.name))
            .GroupBy(row => row.name)
            .OrderByDescending(group => group.Count())
            .ThenBy(group => group.Key, StringComparer.OrdinalIgnoreCase)
            .Take(limit)
            .Select(group => new
            {
                name = group.Key,
                count = group.Count(),
                sample_type = group.Select(row => row.type).FirstOrDefault(type => !string.IsNullOrWhiteSpace(type))
            })
            .Cast<object>()
            .ToArray();
    }

    static int? TryGetCount(object? value)
    {
        if (value is null)
        {
            return null;
        }
        try
        {
            object? countValue = GetPropertyValue(value, "Count");
            return countValue is null ? null : Convert.ToInt32(countValue);
        }
        catch
        {
            return null;
        }
    }

    static ParameterInfo[] GetParametersSafely(MethodInfo method)
    {
        try
        {
            return method.GetParameters();
        }
        catch
        {
            return Array.Empty<ParameterInfo>();
        }
    }

    static string GetParameterTypeNameSafely(ParameterInfo parameter)
    {
        try
        {
            return parameter.ParameterType.FullName ?? parameter.ParameterType.Name;
        }
        catch
        {
            return "";
        }
    }

    static string GetReturnTypeNameSafely(MethodInfo method)
    {
        try
        {
            return method.ReturnType.FullName ?? method.ReturnType.Name;
        }
        catch
        {
            return "";
        }
    }

    static string SafeMethodSignature(MethodInfo method)
    {
        try
        {
            return method.ToString() ?? method.Name;
        }
        catch (Exception ex)
        {
            return method.Name + " <signature unavailable: " + Unwrap(ex).Message + ">";
        }
    }

    static object ModifyStructure(JsonElement payload)
    {
        object setup = LoadProjectAndSelectModel(payload, "modify-structure", out Assembly[] assemblies, out object project, out object model, out object[] availableModels, out string selectionReason, out object? earlyReturn);
        if (earlyReturn is not null)
        {
            return earlyReturn;
        }

        string install = (string)setup.GetType().GetProperty("Install")!.GetValue(setup)!;
        string modelPath = (string)setup.GetType().GetProperty("ModelPath")!.GetValue(setup)!;
        string? resultPath = (string?)setup.GetType().GetProperty("ResultPath")!.GetValue(setup);
        string operation = GetString(payload, "operation") ?? "create_object";
        if (string.IsNullOrWhiteSpace(resultPath))
        {
            return new
            {
                ok = false,
                action = "modify-structure",
                error = "output_model_path or result_model_path is required so the source model is not modified.",
                model_path = modelPath
            };
        }

        object? intelligentObjects = GetPropertyValue(model, "IntelligentObjects");
        intelligentObjects ??= GetPropertyValue(GetPropertyValue(model, "Facility") ?? model, "IntelligentObjects");
        if (intelligentObjects is null)
        {
            return new
            {
                ok = false,
                action = "modify-structure",
                error = "Selected model does not expose IntelligentObjects.",
                model_selection = new { available = availableModels, selected = GetName(model), reason = selectionReason }
            };
        }

        var warnings = new List<string>();
        object? created;
        string? createSignature;
        if (operation is "create_link" or "create_path")
        {
            created = CreateLinkObject(assemblies, intelligentObjects, payload, warnings, out createSignature);
        }
        else if (operation is "create_object" or "create_node")
        {
            created = CreatePhysicalObject(assemblies, intelligentObjects, payload, warnings, out createSignature);
        }
        else
        {
            return new
            {
                ok = false,
                action = "modify-structure",
                error = $"Unsupported operation: {operation}",
                supported_operations = new[] { "create_object", "create_node", "create_link", "create_path" }
            };
        }

        if (created is null)
        {
            return new
            {
                ok = false,
                action = "modify-structure",
                operation,
                model_path = modelPath,
                output_model_path = resultPath,
                warnings
            };
        }

        string? requestedName = GetString(payload, "name");
        if (!string.IsNullOrWhiteSpace(requestedName))
        {
            if (!TrySetPropertyValue(created, "Name", requestedName!, out string? setNameError))
            {
                warnings.Add($"Created object name could not be set through the API: {setNameError}");
            }
        }

        Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(resultPath!))!);
        bool saved = SaveProject(assemblies, project, resultPath!, out string? saveSignature);
        bool reloaded = false;
        string[] reloadErrors = Array.Empty<string>();
        if (saved && GetBool(payload, "validate_saved_model"))
        {
            object? reloadedProject = LoadProject(assemblies, resultPath!, out _, out _, out reloadErrors);
            reloaded = reloadedProject is not null;
            if (!reloaded)
            {
                warnings.Add("The derived model was saved but could not be reloaded by the Simio API.");
            }
        }

        return new
        {
            ok = saved,
            action = "modify-structure",
            backend = "local_dotnet_helper",
            simio_install_path = install,
            operation,
            model_path = modelPath,
            output_model_path = resultPath,
            statuses = new
            {
                project_loaded = true,
                model_selected = true,
                structure_modified = true,
                result_saved = saved,
                saved_model_reloaded = reloaded
            },
            model_selection = new { available = availableModels, selected = GetName(model), reason = selectionReason },
            created = DescribeObject(created),
            create_method = createSignature,
            project_save_method = saveSignature,
            reload_errors = reloadErrors,
            warnings
        };
    }

    static object? CreatePhysicalObject(Assembly[] assemblies, object intelligentObjects, JsonElement payload, List<string> warnings, out string? signature)
    {
        string typeName = GetString(payload, "object_type") ?? GetString(payload, "node_type") ?? "BasicNode";
        JsonElement locationElement = payload.TryGetProperty("location", out JsonElement location) ? location : default;
        object facilityLocation = CreateFacilityLocation(assemblies, locationElement);
        MethodInfo? createObject = intelligentObjects.GetType()
            .GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
            .FirstOrDefault(m =>
            {
                if (m.Name != "CreateObject")
                {
                    return false;
                }
                ParameterInfo[] parameters = m.GetParameters();
                return parameters.Length == 2 &&
                    parameters[0].ParameterType == typeof(string) &&
                    parameters[1].ParameterType.FullName == "SimioAPI.FacilityLocation";
            });
        if (createObject is null)
        {
            signature = null;
            warnings.Add("CreateObject(string, FacilityLocation) was not found.");
            return null;
        }

        try
        {
            object? created = createObject.Invoke(intelligentObjects, [typeName, facilityLocation]);
            signature = createObject.ToString();
            ApplyLocationIfPossible(assemblies, created, locationElement, warnings);
            return created;
        }
        catch (Exception ex)
        {
            signature = createObject.ToString();
            warnings.Add($"CreateObject failed: {Unwrap(ex).Message}");
            return null;
        }
    }

    static object? CreateLinkObject(Assembly[] assemblies, object intelligentObjects, JsonElement payload, List<string> warnings, out string? signature)
    {
        string typeName = GetString(payload, "link_type") ?? GetString(payload, "object_type") ?? "Path";
        string fromName = RequiredString(payload, "from_node");
        string toName = RequiredString(payload, "to_node");
        object? fromNode = FindNodeObject(intelligentObjects, fromName);
        object? toNode = FindNodeObject(intelligentObjects, toName);
        if (fromNode is null || toNode is null)
        {
            signature = null;
            warnings.Add($"Node lookup failed. from_node found: {fromNode is not null}; to_node found: {toNode is not null}.");
            return null;
        }

        Array vertices = CreateFacilityLocationArray(assemblies, payload);
        MethodInfo? createLink = intelligentObjects.GetType()
            .GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
            .FirstOrDefault(m =>
            {
                if (m.Name != "CreateLink")
                {
                    return false;
                }
                ParameterInfo[] parameters = m.GetParameters();
                return parameters.Length == 4 &&
                    parameters[0].ParameterType == typeof(string) &&
                    parameters[1].ParameterType.FullName == "SimioAPI.INodeObject" &&
                    parameters[2].ParameterType.FullName == "SimioAPI.INodeObject";
            });
        if (createLink is null)
        {
            signature = null;
            warnings.Add("CreateLink(string, INodeObject, INodeObject, IEnumerable<FacilityLocation>) was not found.");
            return null;
        }

        try
        {
            object? created = createLink.Invoke(intelligentObjects, [typeName, fromNode, toNode, vertices]);
            signature = createLink.ToString();
            return created;
        }
        catch (Exception ex)
        {
            signature = createLink.ToString();
            warnings.Add($"CreateLink failed: {Unwrap(ex).Message}");
            return null;
        }
    }

    static object LoadProjectAndSelectModel(
        JsonElement payload,
        string action,
        out Assembly[] assemblies,
        out object project,
        out object model,
        out object[] availableModels,
        out string selectionReason,
        out object? earlyReturn)
    {
        string install = FindSimioInstall(GetString(payload, "simio_install_path"));
        string modelPath = RequiredString(payload, "model_path");
        string? modelName = GetString(payload, "model_name");
        string? resultPath = GetString(payload, "result_model_path") ?? GetString(payload, "output_model_path");
        bool saveResult = GetBool(payload, "save_result_model");

        assemblies = Array.Empty<Assembly>();
        project = new object();
        model = new object();
        availableModels = Array.Empty<object>();
        selectionReason = "";
        earlyReturn = null;

        if (!File.Exists(modelPath))
        {
            earlyReturn = new { ok = false, action, error = "Model path does not exist.", model_path = modelPath };
            return new { Install = install, ModelPath = modelPath, ResultPath = resultPath, SaveResult = saveResult, LoadSignature = (string?)null, LoadType = (string?)null };
        }

        assemblies = LoadSimioAssemblies(install);
        object? loadedProject = LoadProject(assemblies, modelPath, out string? loadSignature, out string? loadType, out string[] loadErrors);
        if (loadedProject is null)
        {
            earlyReturn = new
            {
                ok = false,
                action,
                error = "No compatible project load method succeeded.",
                load_errors = loadErrors,
                candidate_load_methods = FindStaticMethods(assemblies, ["LoadProject", "OpenProject", "Load"])
                    .Select(m => new { type = m.DeclaringType?.FullName, name = m.Name, signature = m.ToString() })
                    .ToArray()
            };
            return new { Install = install, ModelPath = modelPath, ResultPath = resultPath, SaveResult = saveResult, LoadSignature = loadSignature, LoadType = loadType };
        }

        project = loadedProject;
        object? selectedModel = SelectModel(project, modelName, out availableModels, out selectionReason);
        if (selectedModel is null)
        {
            earlyReturn = new
            {
                ok = false,
                action,
                statuses = new { project_loaded = true, model_selected = false, result_saved = false },
                project_type = project.GetType().FullName,
                project_interfaces = project.GetType().GetInterfaces().Select(i => i.FullName).ToArray(),
                project_properties = project.GetType().GetProperties(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance).Select(p => p.Name).ToArray(),
                model_selection = new { available = availableModels, reason = selectionReason },
                error = "No model could be selected."
            };
            return new { Install = install, ModelPath = modelPath, ResultPath = resultPath, SaveResult = saveResult, LoadSignature = loadSignature, LoadType = loadType };
        }

        model = selectedModel;
        earlyReturn = null;
        return new { Install = install, ModelPath = modelPath, ResultPath = resultPath, SaveResult = saveResult, LoadSignature = loadSignature, LoadType = loadType };
    }

    static string FindSimioInstall(string? explicitPath)
    {
        foreach (string? candidate in new[]
        {
            explicitPath,
            @"D:\Program Files\Simio LLC\Simio",
            @"C:\Program Files\Simio LLC\Simio",
            @"C:\Program Files (x86)\Simio LLC\Simio"
        })
        {
            if (!string.IsNullOrWhiteSpace(candidate) && File.Exists(Path.Combine(candidate, "SimioAPI.dll")))
            {
                return Path.GetFullPath(candidate);
            }
        }
        throw new DirectoryNotFoundException("Simio install path was not found.");
    }

    static Assembly[] LoadSimioAssemblies(string install)
    {
        AssemblyLoadContext.Default.Resolving += (_, name) =>
        {
            string candidate = Path.Combine(install, name.Name + ".dll");
            return File.Exists(candidate) ? AssemblyLoadContext.Default.LoadFromAssemblyPath(candidate) : null;
        };

        string[] names =
        [
            "SimioEnums.dll",
            "SimioTypes.dll",
            "SimioAPI.dll",
            "Simio.dll",
            "SimioDLL.dll",
            "SimioAPI.Extensions.dll",
            "SimioReplicationRunner.dll"
        ];
        var assemblies = new List<Assembly>();
        foreach (string name in names)
        {
            string path = Path.Combine(install, name);
            if (File.Exists(path))
            {
                assemblies.Add(AssemblyLoadContext.Default.LoadFromAssemblyPath(path));
            }
        }
        return assemblies.ToArray();
    }

    static object? LoadProject(Assembly[] assemblies, string modelPath, out string? signature, out string? typeName, out string[] errors)
    {
        var errorList = new List<string>();
        foreach (MethodInfo method in FindStaticMethods(assemblies, ["LoadProject", "OpenProject", "Load"]))
        {
            ParameterInfo[] parameters = method.GetParameters();
            if (parameters.Length == 1 && parameters[0].ParameterType == typeof(string))
            {
                try
                {
                    object? value = method.Invoke(null, [Path.GetFullPath(modelPath)]);
                    if (value is not null)
                    {
                        signature = method.ToString();
                        typeName = method.DeclaringType?.FullName;
                        errors = errorList.ToArray();
                        return value;
                    }
                }
                catch (Exception ex)
                {
                    errorList.Add($"{method}: {Unwrap(ex).Message}");
                }
            }
            if (parameters.Length == 2 && parameters[0].ParameterType == typeof(string) && parameters[1].ParameterType.IsByRef)
            {
                try
                {
                    object?[] args = [Path.GetFullPath(modelPath), null];
                    object? value = method.Invoke(null, args);
                    if (args[1] is string[] messages)
                    {
                        errorList.AddRange(messages.Where(m => !string.IsNullOrWhiteSpace(m)));
                    }
                    if (value is not null)
                    {
                        signature = method.ToString();
                        typeName = method.DeclaringType?.FullName;
                        errors = errorList.ToArray();
                        return value;
                    }
                }
                catch (Exception ex)
                {
                    errorList.Add($"{method}: {Unwrap(ex).Message}");
                }
            }
        }
        signature = null;
        typeName = null;
        errors = errorList.ToArray();
        return null;
    }

    static bool SaveProject(Assembly[] assemblies, object project, string resultPath, out string? signature)
    {
        foreach (MethodInfo method in FindStaticMethods(assemblies, ["SaveProject", "Save"]))
        {
            ParameterInfo[] parameters = method.GetParameters();
            if (parameters.Length == 2 && parameters[1].ParameterType == typeof(string))
            {
                try
                {
                    method.Invoke(null, [project, Path.GetFullPath(resultPath)]);
                    signature = method.ToString();
                    return File.Exists(resultPath);
                }
                catch
                {
                }
            }
            if (parameters.Length == 3 && parameters[1].ParameterType == typeof(string) && parameters[2].ParameterType.IsByRef)
            {
                try
                {
                    object?[] args = [project, Path.GetFullPath(resultPath), null];
                    object? returnValue = method.Invoke(null, args);
                    signature = method.ToString();
                    if (returnValue is bool saved && !saved)
                    {
                        return false;
                    }
                    return File.Exists(resultPath);
                }
                catch
                {
                }
            }
        }

        foreach (string name in new[] { "Save", "SaveAs" })
        {
            foreach (MethodInfo method in project.GetType().GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance).Where(m => m.Name == name))
            {
                ParameterInfo[] parameters = method.GetParameters();
                if (parameters.Length == 1 && parameters[0].ParameterType == typeof(string))
                {
                    try
                    {
                        method.Invoke(project, [Path.GetFullPath(resultPath)]);
                        signature = method.ToString();
                        return File.Exists(resultPath);
                    }
                    catch
                    {
                    }
                }
            }
        }

        signature = null;
        return false;
    }

    static bool InvokeRunPlan(object plan, bool allowDesignErrors, out string? signature)
    {
        Type planType = plan.GetType();
        MethodInfo? optionsRun = planType.GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
            .FirstOrDefault(m => m.Name == "RunPlan" && m.GetParameters().Length == 1);
        if (optionsRun is not null)
        {
            Type optionsType = optionsRun.GetParameters()[0].ParameterType;
            object? options = Activator.CreateInstance(optionsType);
            if (options is not null)
            {
                foreach (string propertyName in new[] { "AllowDesignErrors", "AllowDesignErrorsDuringRun", "IgnoreDesignErrors" })
                {
                    PropertyInfo? property = optionsType.GetProperty(propertyName);
                    if (property?.CanWrite == true && property.PropertyType == typeof(bool))
                    {
                        property.SetValue(options, allowDesignErrors);
                    }
                }
                optionsRun.Invoke(plan, [options]);
                signature = optionsRun.ToString();
                return true;
            }
        }

        MethodInfo? noArgRun = planType.GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
            .FirstOrDefault(m => m.Name == "RunPlan" && m.GetParameters().Length == 0);
        if (noArgRun is not null)
        {
            noArgRun.Invoke(plan, []);
            signature = noArgRun.ToString();
            return true;
        }

        signature = null;
        return false;
    }

    static bool InvokeNoArg(object target, string methodName, out string? signature, out string? error)
    {
        foreach (MethodInfo method in target.GetType().GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance).Where(m => m.Name == methodName && m.GetParameters().Length == 0))
        {
            try
            {
                method.Invoke(target, []);
                signature = method.ToString();
                error = null;
                return true;
            }
            catch (Exception ex)
            {
                signature = method.ToString();
                error = Unwrap(ex).Message;
                return false;
            }
        }
        signature = null;
        error = $"No zero-argument {methodName} method was found.";
        return false;
    }

    static object? SelectModel(object project, string? requestedName, out object[] available, out string reason)
    {
        object? models = GetPropertyValue(project, "Models") ?? GetPropertyValue(project, "ModelList");
        var rows = new List<(object Model, string? Name, bool HasPlan)>();
        foreach (object model in EnumerateSimioCollection(models))
        {
            rows.Add((model, GetName(model), GetPropertyValue(model, "Plan") is not null));
        }
        available = rows.Select(r => new { name = r.Name, has_plan = r.HasPlan }).Cast<object>().ToArray();
        if (!string.IsNullOrWhiteSpace(requestedName))
        {
            object? selected = rows.FirstOrDefault(r => string.Equals(r.Name, requestedName, StringComparison.Ordinal)).Model;
            reason = "Selected by requested model_name.";
            return selected;
        }

        object? preferred = rows.FirstOrDefault(r => r.Name == "Model" && r.HasPlan).Model;
        preferred ??= rows.FirstOrDefault(r => r.Name != "ModelEntity" && r.HasPlan).Model;
        preferred ??= rows.FirstOrDefault().Model;
        reason = "Selected preferred model with a plan.";
        return preferred;
    }

    static object? SelectExperiment(object project, object model, string? requestedName, out object[] available, out string reason)
    {
        var rows = new List<(object Experiment, string? Name, string Source, string TypeName, string[] RunMethods)>();
        foreach ((string label, object owner) in new[] { ("model", model), ("project", project) })
        {
            foreach (PropertyInfo property in owner.GetType().GetProperties(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance))
            {
                string propertyType = property.PropertyType.FullName ?? property.PropertyType.Name;
                if (!property.Name.Contains("Experiment", StringComparison.OrdinalIgnoreCase) &&
                    !propertyType.Contains("Experiment", StringComparison.OrdinalIgnoreCase))
                {
                    continue;
                }

                object? value = null;
                try
                {
                    value = property.GetValue(owner);
                }
                catch
                {
                }

                foreach (object experiment in EnumerateExperimentCandidates(value))
                {
                    if (rows.Any(row => ReferenceEquals(row.Experiment, experiment)))
                    {
                        continue;
                    }
                    rows.Add((
                        experiment,
                        GetName(experiment),
                        $"{label}.{property.Name}",
                        experiment.GetType().FullName ?? experiment.GetType().Name,
                        experiment.GetType()
                            .GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
                            .Where(m => m.Name == "Run")
                            .Select(m => m.ToString() ?? m.Name)
                            .ToArray()
                    ));
                }
            }
        }
        available = rows
            .Select(r => new { name = r.Name, source = r.Source, type = r.TypeName, run_methods = r.RunMethods })
            .Cast<object>()
            .ToArray();
        if (!string.IsNullOrWhiteSpace(requestedName))
        {
            reason = "Selected by requested experiment_name.";
            return rows.FirstOrDefault(r => string.Equals(r.Name, requestedName, StringComparison.Ordinal)).Experiment;
        }
        reason = rows.Count > 0
            ? "Selected first SimioAPI.IExperiment object."
            : "No SimioAPI.IExperiment objects were found on project/model experiment properties.";
        return rows.FirstOrDefault().Experiment;
    }

    static IEnumerable<object> EnumerateExperimentCandidates(object? value)
    {
        if (value is null)
        {
            yield break;
        }
        if (IsExperimentObject(value))
        {
            yield return value;
            yield break;
        }
        foreach (object item in EnumerateSimioCollection(value))
        {
            if (IsExperimentObject(item))
            {
                yield return item;
            }
        }
    }

    static bool IsExperimentObject(object target)
    {
        Type type = target.GetType();
        if (type.GetInterfaces().Any(i => i.FullName == "SimioAPI.IExperiment"))
        {
            return true;
        }

        bool hasRun = type.GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
            .Any(m => m.Name == "Run" && m.GetParameters().Length == 0);
        bool hasExperimentShape = GetPropertyValue(target, "Scenarios") is not null &&
            GetPropertyValue(target, "RunSetup") is not null;
        return hasRun && hasExperimentShape &&
            (type.FullName?.Contains("Experiment", StringComparison.OrdinalIgnoreCase) == true);
    }

    static IEnumerable<MethodInfo> FindStaticMethods(Assembly[] assemblies, string[] names)
    {
        var nameSet = names.ToHashSet(StringComparer.Ordinal);
        return assemblies
            .SelectMany(GetTypesSafely)
            .SelectMany(t => t.GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static))
            .Where(m => nameSet.Contains(m.Name));
    }

    static IEnumerable<Type> GetTypesSafely(Assembly assembly)
    {
        try
        {
            return assembly.GetTypes();
        }
        catch (ReflectionTypeLoadException ex)
        {
            return ex.Types.Where(t => t is not null)!;
        }
    }

    static object? GetPropertyValue(object target, string name)
    {
        PropertyInfo? property = target.GetType().GetProperty(name, BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
        if (property is not null)
        {
            return property.GetValue(target);
        }
        foreach (Type iface in target.GetType().GetInterfaces())
        {
            property = iface.GetProperty(name);
            if (property is not null)
            {
                return property.GetValue(target);
            }
        }
        return null;
    }

    static bool TrySetPropertyValue(object target, string name, object value, out string? error)
    {
        try
        {
            PropertyInfo? property = target.GetType().GetProperty(name, BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
            if (property is null || !property.CanWrite)
            {
                foreach (Type iface in target.GetType().GetInterfaces())
                {
                    property = iface.GetProperty(name);
                    if (property is not null && property.CanWrite)
                    {
                        break;
                    }
                }
            }
            if (property is null)
            {
                error = $"Property '{name}' was not found.";
                return false;
            }
            if (!property.CanWrite)
            {
                error = $"Property '{name}' is read-only.";
                return false;
            }
            property.SetValue(target, value);
            error = null;
            return true;
        }
        catch (Exception ex)
        {
            error = Unwrap(ex).Message;
            return false;
        }
    }

    static object CreateFacilityLocation(Assembly[] assemblies, JsonElement element)
    {
        Type locationType = assemblies.SelectMany(GetTypesSafely).FirstOrDefault(t => t.FullName == "SimioAPI.FacilityLocation")
            ?? throw new InvalidOperationException("SimioAPI.FacilityLocation type was not found.");
        double x = ReadCoordinate(element, "x", 0, 0);
        double y = ReadCoordinate(element, "y", 1, 0);
        double z = ReadCoordinate(element, "z", 2, 0);

        foreach (ConstructorInfo constructor in locationType.GetConstructors(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance))
        {
            ParameterInfo[] parameters = constructor.GetParameters();
            try
            {
                if (parameters.Length == 3 && parameters.All(p => p.ParameterType == typeof(double)))
                {
                    return constructor.Invoke([x, y, z]);
                }
                if (parameters.Length == 2 && parameters.All(p => p.ParameterType == typeof(double)))
                {
                    return constructor.Invoke([x, y]);
                }
            }
            catch
            {
            }
        }

        string[] signatures = locationType.GetConstructors(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance)
            .Select(c => c.ToString() ?? ".ctor")
            .ToArray();
        throw new InvalidOperationException("No supported FacilityLocation constructor was found: " + string.Join("; ", signatures));
    }

    static double ReadCoordinate(JsonElement element, string propertyName, int arrayIndex, double fallback)
    {
        if (element.ValueKind == JsonValueKind.Object &&
            element.TryGetProperty(propertyName, out JsonElement property) &&
            property.ValueKind == JsonValueKind.Number)
        {
            return property.GetDouble();
        }
        if (element.ValueKind == JsonValueKind.Array && element.GetArrayLength() > arrayIndex)
        {
            JsonElement item = element[arrayIndex];
            if (item.ValueKind == JsonValueKind.Number)
            {
                return item.GetDouble();
            }
        }
        return fallback;
    }

    static Array CreateFacilityLocationArray(Assembly[] assemblies, JsonElement payload)
    {
        Type locationType = assemblies.SelectMany(GetTypesSafely).FirstOrDefault(t => t.FullName == "SimioAPI.FacilityLocation")
            ?? throw new InvalidOperationException("SimioAPI.FacilityLocation type was not found.");
        JsonElement verticesElement = default;
        bool hasVertices = payload.TryGetProperty("vertices", out verticesElement) || payload.TryGetProperty("locations", out verticesElement);
        if (!hasVertices || verticesElement.ValueKind != JsonValueKind.Array)
        {
            return Array.CreateInstance(locationType, 0);
        }

        Array result = Array.CreateInstance(locationType, verticesElement.GetArrayLength());
        int index = 0;
        foreach (JsonElement vertex in verticesElement.EnumerateArray())
        {
            result.SetValue(CreateFacilityLocation(assemblies, vertex), index++);
        }
        return result;
    }

    static void ApplyLocationIfPossible(Assembly[] assemblies, object? target, JsonElement locationElement, List<string> warnings)
    {
        if (target is null || locationElement.ValueKind is JsonValueKind.Undefined or JsonValueKind.Null)
        {
            return;
        }
        try
        {
            object location = CreateFacilityLocation(assemblies, locationElement);
            if (!TrySetPropertyValue(target, "Location", location, out string? error))
            {
                warnings.Add($"Location property could not be set after creation: {error}");
            }
        }
        catch (Exception ex)
        {
            warnings.Add($"Location assignment failed: {Unwrap(ex).Message}");
        }
    }

    static object? FindNodeObject(object intelligentObjects, string name)
    {
        foreach (object candidate in EnumerateSimioCollection(intelligentObjects))
        {
            if (!IsNodeObject(candidate))
            {
                continue;
            }
            string? candidateName = GetName(candidate);
            if (string.Equals(candidateName, name, StringComparison.Ordinal))
            {
                return candidate;
            }
        }
        return null;
    }

    static bool IsNodeObject(object target) =>
        target.GetType().GetInterfaces().Any(i => i.FullName == "SimioAPI.INodeObject");

    static object DescribeObject(object? target)
    {
        if (target is null)
        {
            return new { exists = false };
        }
        return new
        {
            exists = true,
            name = GetName(target),
            type = target.GetType().FullName,
            interfaces = target.GetType().GetInterfaces().Select(i => i.FullName).Where(n => n is not null).ToArray(),
            location = DescribeLocation(GetPropertyValue(target, "Location"))
        };
    }

    static object? DescribeLocation(object? location)
    {
        if (location is null)
        {
            return null;
        }
        return new
        {
            type = location.GetType().FullName,
            value = location.ToString()
        };
    }

    static IEnumerable<object> EnumerateSimioCollection(object? collection)
    {
        if (collection is null)
        {
            yield break;
        }
        if (collection is System.Collections.IEnumerable enumerable)
        {
            foreach (object item in enumerable)
            {
                yield return item;
            }
            yield break;
        }

        object? countValue = GetPropertyValue(collection, "Count");
        if (countValue is null)
        {
            yield break;
        }
        int count = Convert.ToInt32(countValue);
        PropertyInfo? itemProperty = collection.GetType().GetProperty("Item", [typeof(int)]);
        MethodInfo? getItem = collection.GetType().GetMethod("get_Item", [typeof(int)]);
        for (int i = 0; i < count; i++)
        {
            object? item = itemProperty?.GetValue(collection, [i]) ?? getItem?.Invoke(collection, [i]);
            if (item is not null)
            {
                yield return item;
            }
        }
    }

    static Exception Unwrap(Exception ex) => ex is TargetInvocationException { InnerException: not null } ? ex.InnerException : ex;

    static string? GetName(object target) => GetPropertyValue(target, "Name")?.ToString();

    static string? GetString(JsonElement payload, string name) =>
        payload.TryGetProperty(name, out JsonElement value) && value.ValueKind == JsonValueKind.String ? value.GetString() : null;

    static string RequiredString(JsonElement payload, string name) =>
        GetString(payload, name) ?? throw new ArgumentException($"Missing required string: {name}");

    static bool GetBool(JsonElement payload, string name) =>
        payload.TryGetProperty(name, out JsonElement value) && value.ValueKind is JsonValueKind.True or JsonValueKind.False && value.GetBoolean();

    static int GetInt(JsonElement payload, string name, int defaultValue) =>
        payload.TryGetProperty(name, out JsonElement value) && value.ValueKind == JsonValueKind.Number && value.TryGetInt32(out int result)
            ? result
            : defaultValue;

    static string[] ReadStringArray(JsonElement payload, string name)
    {
        if (!payload.TryGetProperty(name, out JsonElement value) || value.ValueKind != JsonValueKind.Array)
        {
            return Array.Empty<string>();
        }
        return value.EnumerateArray()
            .Where(item => item.ValueKind == JsonValueKind.String)
            .Select(item => item.GetString())
            .Where(item => !string.IsNullOrWhiteSpace(item))
            .Cast<string>()
            .ToArray();
    }

    static Dictionary<string, string> ReadStringMap(JsonElement payload, string name)
    {
        if (!payload.TryGetProperty(name, out JsonElement value) || value.ValueKind != JsonValueKind.Object)
        {
            return new Dictionary<string, string>(StringComparer.Ordinal);
        }
        return ReadStringMap(value);
    }

    static Dictionary<string, string> ReadStringMap(JsonElement value)
    {
        var result = new Dictionary<string, string>(StringComparer.Ordinal);
        if (value.ValueKind != JsonValueKind.Object)
        {
            return result;
        }
        foreach (JsonProperty property in value.EnumerateObject())
        {
            if (property.Value.ValueKind == JsonValueKind.String)
            {
                string? text = property.Value.GetString();
                if (text is not null)
                {
                    result[property.Name] = text;
                }
            }
            else if (property.Value.ValueKind is JsonValueKind.Number or JsonValueKind.True or JsonValueKind.False)
            {
                result[property.Name] = property.Value.ToString();
            }
        }
        return result;
    }

    static void WriteJson(object value) => Console.WriteLine(JsonSerializer.Serialize(value, JsonOptions));
}
