import type { FC, ReactNode } from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import type { Config } from "@/types";

// Educational explainer of the privacy posture. The zone diagram + banner come
// straight from the bridge (demo/explainer.py). Content-free — informational.
export const PrivacyDialog: FC<{ config: Config; trigger: ReactNode }> = ({
  config,
  trigger,
}) => {
  // Strip the ```fences``` the server wraps the ASCII diagram in.
  const zones = config.zones.replace(/```/g, "").trim();
  return (
    <Dialog>
      <DialogTrigger asChild>{trigger}</DialogTrigger>
      <DialogContent className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Privacy posture</DialogTitle>
          <DialogDescription>{config.banner}</DialogDescription>
        </DialogHeader>
        <pre className="bg-muted/50 text-muted-foreground overflow-x-auto rounded-lg border p-3 text-[11px] leading-tight">
          {zones}
        </pre>
        <p className="text-muted-foreground text-xs">
          Every model call goes through the Neural Crypto router. The only
          deliberate outbound destinations are the router, gated Brave search,
          and (for sign-in only) Google's public keys — enforced by a
          socket-level egress allowlist.
        </p>
      </DialogContent>
    </Dialog>
  );
};
