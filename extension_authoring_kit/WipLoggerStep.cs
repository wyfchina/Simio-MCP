using System;
using SimioAPI.Extensions;

namespace Company.Simio.Extensions
{
    // Skeleton only. Complete against the SimioAPI.Extensions version installed
    // with your target Simio Desktop/headless runtime.
    public class WipLoggerStep : IStepDefinition
    {
        public string Name => "WipLoggerStep";
        public string Description => "Logs selected WIP state into a configured Simio table.";
        public Guid UniqueID => new Guid("d7bfe8e1-19e8-4bb5-8d9d-2d10ce5b45d1");

        // Add Simio extension properties here, for example target table and
        // entity state expression. MCP should write these through a governed
        // model parameter table or Simio-supported extension property surface.
        //
        // Runtime behavior belongs here, inside the precompiled extension.
        // MCP must not generate arbitrary internal Process/Step token flow.
    }
}
