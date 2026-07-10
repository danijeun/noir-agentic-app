import { useState, type FC, type ReactNode } from "react";
import { UserCog } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import * as auth from "@/auth";
import type { Me } from "@/auth";

const Input: FC<React.InputHTMLAttributes<HTMLInputElement>> = ({
  className,
  ...props
}) => (
  <input
    className={cn(
      "border-border/60 focus:border-foreground/30 w-full rounded-lg border bg-background px-3 py-2 text-sm outline-none",
      className,
    )}
    {...props}
  />
);

// Profile panel for password accounts: change password + delete account. Hidden
// for Google identities (their sub is not in the local credential store, so the
// password routes 400/404). The caller passes `passwordAccount`.
export const AccountDialog: FC<{
  user: Me;
  passwordAccount: boolean;
  trigger?: ReactNode;
}> = ({ user, passwordAccount, trigger }) => {
  const [open, setOpen] = useState(false);
  const [oldPw, setOldPw] = useState("");
  const [newPw, setNewPw] = useState("");
  const [msg, setMsg] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);

  const changePassword = async () => {
    setMsg(null);
    try {
      await auth.changePassword(oldPw, newPw);
      setOldPw("");
      setNewPw("");
      setMsg({ kind: "ok", text: "Password updated." });
    } catch (e) {
      setMsg({ kind: "err", text: (e as Error).message });
    }
  };

  const deleteAccount = async () => {
    try {
      await auth.deleteAccount();
      window.location.reload();
    } catch (e) {
      setMsg({ kind: "err", text: (e as Error).message });
    }
  };

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        {trigger ?? (
          <button
            className="text-muted-foreground hover:text-foreground"
            title="Account"
            aria-label="Account"
          >
            <UserCog className="size-4" />
          </button>
        )}
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Account</DialogTitle>
          <DialogDescription>
            {user.email}
            {user.verified === false && " · email not verified"}
          </DialogDescription>
        </DialogHeader>

        {passwordAccount && (
          <div className="flex flex-col gap-2 py-2">
            <label className="text-sm font-medium">Change password</label>
            <Input
              type="password"
              placeholder="Current password"
              autoComplete="current-password"
              value={oldPw}
              onChange={(e) => setOldPw(e.target.value)}
            />
            <Input
              type="password"
              placeholder="New password (min 8 characters)"
              autoComplete="new-password"
              minLength={8}
              value={newPw}
              onChange={(e) => setNewPw(e.target.value)}
            />
            <Button
              size="sm"
              className="self-start"
              disabled={!oldPw || newPw.length < 8}
              onClick={() => void changePassword()}
            >
              Update password
            </Button>
          </div>
        )}

        {msg && (
          <p
            className={cn(
              "text-xs",
              msg.kind === "ok" ? "text-emerald-500" : "text-destructive",
            )}
          >
            {msg.text}
          </p>
        )}

        <div className="border-destructive/30 mt-2 flex flex-col gap-2 rounded-lg border p-3">
          <div className="text-sm font-medium">Delete account</div>
          <p className="text-muted-foreground text-xs">
            Permanently removes your credentials and all encrypted conversations
            and documents on this host. This cannot be undone.
          </p>
          {confirmDelete ? (
            <div className="flex gap-2">
              <Button variant="destructive" size="sm" onClick={() => void deleteAccount()}>
                Yes, delete everything
              </Button>
              <Button variant="ghost" size="sm" onClick={() => setConfirmDelete(false)}>
                Cancel
              </Button>
            </div>
          ) : (
            <Button
              variant="outline"
              size="sm"
              className="self-start"
              onClick={() => setConfirmDelete(true)}
            >
              Delete my account
            </Button>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
};
