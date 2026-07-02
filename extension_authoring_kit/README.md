# Simio Extension Authoring Kit

This kit documents the supported fourth-phase path for deep Process behavior:
write deep logic in a precompiled Simio User Extension, then let Simio MCP
validate and parameterize that extension-backed fragment.

## Boundary

Simio MCP does not generate free-form Add-on Process, Step, or token-flow logic.
The extension owns deep runtime behavior. MCP owns:

- Process Design Contract validation.
- Template and fragment selection.
- Extension registry and DLL/interface probing.
- Controlled parameter-table updates in a derived `.spfx`.
- Optional headless run and Desktop-readiness evidence collection.

## Expected Flow

1. Implement a Simio User Extension DLL, such as a custom `IStepDefinition`.
2. Install the DLL where Simio Desktop/headless execution can load it.
3. Register it in `simio_mcp_config.json` under `extension_registry`.
4. Register an `extension_backed_process_fragment` under the template.
5. Validate the contract:

   ```powershell
   python -m simio_mcp.server --call simio_validate_process_design_contract "{""template_id"":""bicycle-template"",""fragment_id"":""extension_backed_wip_logger"",""contract"":{""trigger"":""BeforeProcessing"",""implementation"":{""kind"":""extension_backed_fragment"",""fragment_id"":""extension_backed_wip_logger""},""parameters"":{""target_table"":""WipLog"",""entity_state"":""ModelEntity.Priority""}}}"
   ```

6. Apply only after extension availability is proven:

   ```powershell
   python -m simio_mcp.server --call simio_apply_extension_fragment "{""model_path"":""model\\SchedulingBicycleAssembly.spfx"",""output_model_path"":""runs\\extension_wip_logger.spfx"",""template_id"":""bicycle-template"",""fragment_id"":""extension_backed_wip_logger"",""variables"":{""target_table"":""WipLog"",""entity_state"":""ModelEntity.Priority""},""probe"":true}"
   ```

## Files

- `WipLoggerStep.cs`: skeleton for a custom step extension.
- `process-design-contract.example.json`: example contract accepted by MCP.

The skeleton intentionally omits business-specific runtime implementation.
Use the installed Simio API documentation and official examples to complete and
compile the DLL for your Simio version.
