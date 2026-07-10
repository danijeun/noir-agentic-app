"use client";

import { type FC, type HTMLAttributes } from "react";
import { cn } from "@/lib/utils";

// Lightweight code renderer for markdown fenced blocks. We deliberately avoid a
// heavy syntax-highlighting dependency (and any runtime grammar fetch) — the
// demo runs offline behind the egress guard, so plain monospace is the right
// call. Drop-in for assistant-ui's SyntaxHighlighter slot.
type SyntaxHighlighterProps = HTMLAttributes<HTMLPreElement> & {
  language?: string;
  code: string;
};

export const SyntaxHighlighter: FC<SyntaxHighlighterProps> = ({
  code,
  language: _language,
  className,
  ...rest
}) => {
  return (
    <pre
      className={cn(
        "aui-md-pre overflow-x-auto rounded-lg p-3 text-sm",
        className,
      )}
      {...rest}
    >
      <code>{code}</code>
    </pre>
  );
};
