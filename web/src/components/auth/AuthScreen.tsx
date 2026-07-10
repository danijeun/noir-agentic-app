import { useState, type FC, type FormEvent, type ReactNode } from "react";
import { Logo } from "@/components/Logo";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import * as auth from "@/auth";
import type { Config } from "@/types";

type View = "signin" | "signup" | "forgot" | "reset";

const Input: FC<React.InputHTMLAttributes<HTMLInputElement>> = ({
  className,
  ...props
}) => (
  <input
    className={cn(
      "border-border/60 focus:border-foreground/30 w-full rounded-lg border bg-background px-3 py-2 text-sm outline-none transition-colors",
      className,
    )}
    {...props}
  />
);

// A copyable host-local token panel. These tokens are shown here (option A) in
// place of an email — nothing is ever sent off the host.
const TokenNote: FC<{ label: string; token: string }> = ({ label, token }) => (
  <div className="bg-muted/50 text-muted-foreground rounded-lg border p-3 text-left text-xs">
    <div className="mb-1 font-medium">{label}</div>
    <code className="text-foreground break-all">{token}</code>
  </div>
);

export const AuthScreen: FC<{ config: Config; onAuthed: () => void }> = ({
  config,
  onAuthed,
}) => {
  const [view, setView] = useState<View>("signin");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [resetToken, setResetToken] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [verifyToken, setVerifyToken] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const run = async (fn: () => Promise<void>) => {
    setError(null);
    setBusy(true);
    try {
      await fn();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (view === "signin") {
      void run(async () => {
        await auth.loginPassword(email, password);
        onAuthed();
      });
    } else if (view === "signup") {
      void run(async () => {
        const { verifyToken } = await auth.signup(email, password);
        setVerifyToken(verifyToken);
        onAuthed();
      });
    } else if (view === "forgot") {
      void run(async () => {
        const token = await auth.forgotPassword(email);
        // Option A: the reset token is shown here, not emailed. If the email is
        // unknown the server returns null — we still advance, revealing nothing.
        setResetToken(token ?? "");
        setView("reset");
      });
    } else {
      void run(async () => {
        await auth.resetPassword(resetToken, password);
        setView("signin");
        setPassword("");
      });
    }
  };

  const titles: Record<View, string> = {
    signin: "Sign in",
    signup: "Create your account",
    forgot: "Reset your password",
    reset: "Set a new password",
  };

  return (
    <div className="grid h-screen w-screen place-items-center bg-background">
      <div className="flex w-96 flex-col items-center gap-5 rounded-xl border bg-card p-8 text-center shadow-sm">
        <div className="ring-border/60 grid size-16 place-items-center rounded-2xl bg-muted/40 ring-1">
          <Logo className="size-12 rounded-xl" />
        </div>
        <div>
          <h1 className="text-lg font-semibold">{titles[view]}</h1>
          <p className="text-muted-foreground mt-1 text-sm">
            Your conversations and documents stay private to your account.
          </p>
        </div>

        {config.password_auth && (
          <form onSubmit={onSubmit} className="flex w-full flex-col gap-3">
            {view !== "reset" && (
              <Input
                type="email"
                placeholder="you@example.com"
                autoComplete="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            )}
            {view === "reset" && (
              <Input
                type="text"
                placeholder="Reset token"
                required
                value={resetToken}
                onChange={(e) => setResetToken(e.target.value)}
              />
            )}
            {view !== "forgot" && (
              <Input
                type="password"
                placeholder={view === "reset" ? "New password" : "Password"}
                autoComplete={view === "signin" ? "current-password" : "new-password"}
                required
                minLength={8}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            )}

            {error && <p className="text-destructive text-left text-xs">{error}</p>}
            {verifyToken && (
              <TokenNote
                label="Account created. Verification token (optional, shown here — not emailed):"
                token={verifyToken}
              />
            )}

            <Button type="submit" className="w-full" disabled={busy}>
              {busy ? "…" : titles[view]}
            </Button>
          </form>
        )}

        {config.password_auth && (
          <AuthFooterLinks view={view} setView={setView} reset={() => setError(null)} />
        )}

        {config.google_client_id && (
          <>
            {config.password_auth && (
              <div className="text-muted-foreground/60 flex w-full items-center gap-2 text-xs">
                <div className="h-px flex-1 bg-border" />
                or
                <div className="h-px flex-1 bg-border" />
              </div>
            )}
            <Button
              variant="outline"
              className="w-full"
              onClick={() => void auth.login(config.google_client_id)}
            >
              Sign in with Google
            </Button>
          </>
        )}
      </div>
    </div>
  );
};

const linkCls = "text-primary hover:underline";

const AuthFooterLinks: FC<{
  view: View;
  setView: (v: View) => void;
  reset: () => void;
}> = ({ view, setView, reset }) => {
  const go = (v: View) => {
    reset();
    setView(v);
  };
  const Link = ({ to, children }: { to: View; children: ReactNode }) => (
    <button type="button" className={linkCls} onClick={() => go(to)}>
      {children}
    </button>
  );
  return (
    <div className="text-muted-foreground flex flex-col gap-1 text-xs">
      {view === "signin" && (
        <>
          <div>
            New here? <Link to="signup">Create an account</Link>
          </div>
          <div>
            Forgot your password? <Link to="forgot">Reset it</Link>
          </div>
        </>
      )}
      {view === "signup" && (
        <div>
          Already have an account? <Link to="signin">Sign in</Link>
        </div>
      )}
      {(view === "forgot" || view === "reset") && (
        <div>
          <Link to="signin">Back to sign in</Link>
        </div>
      )}
    </div>
  );
};
