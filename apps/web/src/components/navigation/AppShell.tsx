import { useAccountPreferencesQuery } from "@/features/account/useAccountData";
import * as Dialog from "@radix-ui/react-dialog";
import { VisuallyHidden } from "@radix-ui/react-visually-hidden";
import { useEffect, useState, type ReactNode } from "react";

import { localLive } from "@/features/data-origin";
import { GlobalHeader } from "@/components/navigation/GlobalHeader";
import { Sidebar } from "@/components/navigation/Sidebar";

export function AppShell({
  children,
  environmentLabel = "Demo",
}: {
  children: ReactNode;
  environmentLabel?: string;
}) {
  const [mobileOpen, setMobileOpen] = useState(false);
  const preferences = useAccountPreferencesQuery();
  const theme = preferences.data?.theme;
  useEffect(() => {
    if (!theme) return;
    const media = window.matchMedia?.("(prefers-color-scheme: light)");
    const apply = () => {
      document.documentElement.dataset.theme = theme === "system" ? (media?.matches ? "light" : "dark") : theme;
    };
    apply();
    media?.addEventListener("change", apply);
    return () => {
      media?.removeEventListener("change", apply);
      delete document.documentElement.dataset.theme;
    };
  }, [theme]);

  return (
    <Dialog.Root open={mobileOpen} onOpenChange={setMobileOpen}>
      <div className="flex min-h-screen bg-[var(--canvas)] text-[var(--text)]">
        <div className="hidden lg:block">
          <div className="sticky top-0 h-screen">
            <Sidebar />
          </div>
        </div>

        <div className="flex min-w-0 flex-1 flex-col">
          <GlobalHeader
            environmentLabel={localLive ? "Local · Live" : environmentLabel}
            showNavTrigger
          />
          <main id="main-content" className="flex-1">
            {children}
          </main>
        </div>
      </div>

      <Dialog.Portal>
        <Dialog.Overlay className="motion-overlay fixed inset-0 z-40 bg-black/60 lg:hidden" />
        <Dialog.Content className="motion-drawer fixed inset-y-0 left-0 z-50 w-[min(100%,280px)] bg-[var(--surface)] shadow-xl outline-none lg:hidden">
          <VisuallyHidden>
            <Dialog.Title>Navigation</Dialog.Title>
          </VisuallyHidden>
          <Sidebar onNavigate={() => setMobileOpen(false)} />
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
