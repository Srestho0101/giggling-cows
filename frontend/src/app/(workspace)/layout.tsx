import { AppShell } from "@/components/app-shell";
import { AuthGate } from "@/components/auth-gate";
import { WorkspaceDateProvider } from "@/components/workspace-date";

export default function WorkspaceLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <AuthGate>
      <WorkspaceDateProvider>
        <AppShell>{children}</AppShell>
      </WorkspaceDateProvider>
    </AuthGate>
  );
}
