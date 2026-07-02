const state = {
  bootstrap: null,
  lastResult: null,
  currentAction: "overview",
};

const workflowTools = {
  overview: "simio_generate_simulation_evidence",
  health: "simio_health_check",
  inspect: "simio_inspect_package",
  evidence: "simio_generate_simulation_evidence",
  runtime: "simio_read_runtime_logs",
  experiment: "simio_normalize_experiment_results",
  desktop: "simio_validate_desktop_readiness",
  metrics: "simio_get_metrics",
};

function el(id) {
  return document.getElementById(id);
}

function pretty(value) {
  return JSON.stringify(value, null, 2);
}

function selectedValue(id) {
  return el(id).value;
}

function timestampSlug() {
  return new Date().toISOString().replace(/[-:.TZ]/g, "").slice(0, 14);
}

function optionList(select, items, fallback) {
  select.innerHTML = "";
  const source = items.length ? items : [{ path: fallback, name: fallback }];
  for (const item of source) {
    const option = document.createElement("option");
    option.value = item.path;
    option.textContent = item.name || item.path;
    select.appendChild(option);
  }
}

function argsForAction(action) {
  return argsForTool(workflowTools[action] || "simio_generate_simulation_evidence");
}

function argsForTool(toolName) {
  const presets = state.bootstrap?.presets || {};
  const sourceModel = selectedValue("sourceModel") || presets.source_model_path;
  const resultModel = selectedValue("resultModel") || presets.result_model_path;
  const runStamp = timestampSlug();
  if (toolName === "simio_health_check") return { write_probe: false };
  if (toolName === "simio_environment_check") return {};
  if (toolName === "simio_list_model_packages") return { directory: "model", recursive: false };
  if (toolName === "simio_inspect_package") return { model_path: sourceModel, include_table_details: false };
  if (toolName === "simio_read_table") return { model_path: sourceModel, table_name: "ManufacturingOrders", limit: 20 };
  if (toolName === "simio_extract_results") return { model_path: resultModel, max_rows: 25 };
  if (toolName === "simio_generate_simulation_evidence") {
    return {
      result_model_path: resultModel,
      source_model_path: sourceModel,
      model_id: "ui-demo",
      run_id: `ui-demo-${new Date().toISOString()}`,
      external_refs: { host_app: "simio-ui-demo", case_id: "demo-case-001" },
    };
  }
  if (toolName === "simio_read_runtime_logs") return { model_path: resultModel, max_table_rows: 5 };
  if (toolName === "simio_normalize_experiment_results") return presets.experiment;
  if (toolName === "simio_validate_desktop_readiness") {
    return {
      model_path: resultModel || presets.desktop_model_path,
      object_names: ["MCP_Node_1"],
      strict: false,
    };
  }
  if (toolName === "simio_validate_structural_semantics") return { model_path: resultModel, object_names: ["MCP_Node_1"] };
  if (toolName === "simio_get_metrics") return { include_recent: true };
  if (toolName === "simio_probe_native_decoders") return { deep_probe: false };
  if (toolName === "simio_cleanup_artifacts") return { dry_run: true };
  if (toolName === "simio_run_plan") {
    return {
      model_path: sourceModel,
      result_model_path: `runs/ui_plan_${runStamp}.result.spfx`,
      save_result_model: true,
      extract_results: true,
      allow_design_errors: false,
      timeout_seconds: 900,
    };
  }
  if (toolName === "simio_run_risk_analysis") {
    return {
      model_path: sourceModel,
      result_model_path: `runs/ui_risk_${runStamp}.result.spfx`,
      save_result_model: true,
      extract_results: true,
      timeout_seconds: 900,
    };
  }
  if (toolName === "simio_run_experiment") {
    return {
      model_path: sourceModel,
      experiment_name: "",
      result_model_path: `runs/ui_experiment_${runStamp}.result.spfx`,
      save_result_model: true,
      extract_results: true,
      timeout_seconds: 900,
    };
  }
  if (toolName === "simio_submit_job") {
    return {
      job_id: `ui-job-${runStamp}`,
      tool_name: "simio_run_plan",
      arguments: {
        model_path: sourceModel,
        result_model_path: `runs/ui_job_${runStamp}.result.spfx`,
        save_result_model: true,
        extract_results: true,
        allow_design_errors: false,
      },
    };
  }
  if (toolName === "simio_get_job_status") return { job_id: "ui-job-id" };
  if (toolName === "simio_cancel_job") return { job_id: "ui-job-id" };
  if (toolName === "simio_list_jobs") return {};
  if (toolName === "simio_explain_result") return { result: state.lastResult || { statuses: { plan_run_completed: true } } };
  return {};
}

function setAction(action) {
  state.currentAction = action;
  document.querySelectorAll(".workflow").forEach((button) => {
    button.classList.toggle("is-active", button.dataset.action === action);
  });
  el("toolSelect").value = workflowTools[action] || "simio_generate_simulation_evidence";
  el("argsEditor").value = pretty(argsForAction(action));
}

async function apiCall(toolName, args) {
  const response = await fetch("/api/call", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ tool_name: toolName, arguments: args }),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Request failed");
  return data;
}

function statusText(result) {
  if (!result) return "未运行";
  if (result.error) return "失败";
  if (result.feasibility?.conclusion) return result.feasibility.conclusion;
  if (result.status) return typeof result.status === "string" ? result.status : JSON.stringify(result.status);
  if (result.schema === "simio.experiment_comparison.v1") return "实验比较完成";
  if (result.schema === "simio.desktop_readiness.v1") return result.desktop_valid ? "Desktop-valid" : result.status;
  if (result.snapshot) return "metrics";
  return "完成";
}

function updateKpis(result) {
  const kpis = result?.kpis || {};
  el("kpiConclusion").textContent = statusText(result);
  el("kpiOps").textContent = kpis.scheduled_operation_count ?? result?.package_count ?? "-";
  const queue = result?.coverage?.queue_semantics || result?.queue_semantics?.coverage || kpis.queue_length;
  el("kpiQueue").textContent = queue ?? "-";
  el("kpiEvidence").textContent = result?.evidence_id || result?.schema || result?.format || "-";
}

function explain(result) {
  if (!result) return "尚无结果。";
  if (result.error) return `调用失败：${result.error.message || result.error}`;
  if (result.schema === "simio.simulation_evidence.v1") {
    const kpis = result.kpis || {};
    const warnings = result.warnings || [];
    return [
      `仿真证据 ${result.evidence_id} 已生成。`,
      `可用结论：${result.feasibility?.conclusion || "未知"}。`,
      `已解析操作数：${kpis.scheduled_operation_count ?? "未提供"}；订单数：${kpis.order_count ?? "未提供"}；迟交订单：${kpis.late_order_count ?? "未提供"}。`,
      warnings.length ? `注意：存在 ${warnings.length} 条 warning，业务发布前需要复核。` : "当前 evidence 没有返回 warning。",
    ].join("\n");
  }
  if (result.schema === "simio.experiment_comparison.v1") {
    const top = result.multi_objective_ranking?.[0] || result.ranking?.[0];
    return [
      "实验比较已按响应变量、置信区间和业务阈值归一化。",
      top ? `当前排序第一：${top.experiment_id}。` : "没有可排序实验。",
      "这一步适合给业务层解释为什么选择某个场景，而不是只比较均值。",
    ].join("\n");
  }
  if (result.schema === "simio.desktop_readiness.v1") {
    const failed = (result.checks || []).filter((check) => check.status === "fail").length;
    const external = (result.checks || []).filter((check) => check.status === "needs_external_evidence").length;
    return [
      `Desktop-readiness 状态：${result.status}。`,
      `失败检查：${failed}；仍需外部 Desktop proof：${external}。`,
      result.desktop_valid
        ? "该报告包含 Desktop 打开无设计错误证明，可以作为 Desktop-valid evidence。"
        : "该报告不会把 headless completed 当成 Desktop-valid。需要补充 Desktop 打开无设计错误证明。",
    ].join("\n");
  }
  if (result.status && result.checks) {
    return `健康状态：${result.status}。检查项数量：${result.checks.length}。`;
  }
  if (result.snapshot) {
    return "观测指标已读取，可用于展示工具调用、失败、队列和解析覆盖情况。";
  }
  if (result.package_readable !== undefined) {
    return `模型包检查完成。可读：${result.package_readable}；表数量：${result.tables?.length ?? 0}；结果 artifact：${result.results?.length ?? 0}。`;
  }
  return "MCP 工具调用完成。查看下方结构化 JSON。";
}

function renderResult(payload) {
  const result = payload.structured || payload;
  state.lastResult = result;
  el("jsonOutput").textContent = pretty(result);
  el("explanation").textContent = explain(result);
  updateKpis(result);
  const status = el("lastStatus");
  status.textContent = payload.is_error ? "error" : "ok";
  status.className = `chip ${payload.is_error ? "bad" : "good"}`;
}

async function runCurrentTool() {
  const status = el("lastStatus");
  status.textContent = "running";
  status.className = "chip neutral";
  try {
    const toolName = selectedValue("toolSelect");
    const args = JSON.parse(el("argsEditor").value || "{}");
    const payload = await apiCall(toolName, args);
    renderResult(payload);
  } catch (error) {
    const result = { error: String(error) };
    state.lastResult = result;
    el("jsonOutput").textContent = pretty(result);
    el("explanation").textContent = `调用失败：${error}`;
    status.textContent = "error";
    status.className = "chip bad";
  }
}

async function bootstrap() {
  const response = await fetch("/api/bootstrap");
  state.bootstrap = await response.json();
  el("rootPath").textContent = state.bootstrap.root;
  optionList(el("sourceModel"), state.bootstrap.models, "model/SchedulingBicycleAssembly.spfx");
  optionList(el("resultModel"), state.bootstrap.runs, "runs/SchedulingBicycleAssembly.result.spfx");
  el("toolSelect").innerHTML = "";
  for (const tool of state.bootstrap.tools) {
    const option = document.createElement("option");
    option.value = tool.name;
    option.textContent = tool.name;
    el("toolSelect").appendChild(option);
  }
  setAction("overview");
}

document.querySelectorAll(".workflow").forEach((button) => {
  button.addEventListener("click", () => setAction(button.dataset.action));
});

el("sourceModel").addEventListener("change", () => setAction(state.currentAction));
el("resultModel").addEventListener("change", () => setAction(state.currentAction));
el("toolSelect").addEventListener("change", () => {
  const tool = selectedValue("toolSelect");
  el("argsEditor").value = pretty(argsForTool(tool));
});
el("runTool").addEventListener("click", runCurrentTool);
el("formatArgs").addEventListener("click", () => {
  el("argsEditor").value = pretty(JSON.parse(el("argsEditor").value || "{}"));
});
el("copyJson").addEventListener("click", async () => {
  await navigator.clipboard.writeText(el("jsonOutput").textContent);
  el("lastStatus").textContent = "copied";
});

bootstrap().catch((error) => {
  el("lastStatus").textContent = "bootstrap error";
  el("lastStatus").className = "chip bad";
  el("jsonOutput").textContent = pretty({ error: String(error) });
});
