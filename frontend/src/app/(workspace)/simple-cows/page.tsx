import { ModulePage } from "@/components/module-page";
import { SimpleCowsWorkspace } from "@/components/simple-cows-workspace";

export default function SimpleCowsPage() {
  return (
    <ModulePage
      title="Simple Cows"
      subtitle="Single-page cow register with 11 simple text fields."
    >
      <SimpleCowsWorkspace />
    </ModulePage>
  );
}
