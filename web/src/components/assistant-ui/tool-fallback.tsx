"use client";

import { type ToolCallMessagePartComponent } from "@assistant-ui/react";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { CheckIcon, ChevronDownIcon, WrenchIcon } from "lucide-react";

// Minimal fallback renderer for native tool-call message parts. The NOIR agent
// does not use the router's (absent) native function-calling — tool use is
// prompted and parsed server-side, and search/gate/quarantine detail is shown
// in RunDetails. So this only renders if a future runtime emits tool-call
// parts; it is intentionally simple.
export const ToolFallback: ToolCallMessagePartComponent = ({
  toolName,
  argsText,
  result,
}) => {
  return (
    <Collapsible className="border-border/60 bg-muted/40 mb-3 w-full rounded-lg border py-2">
      <CollapsibleTrigger className="text-muted-foreground hover:text-foreground flex w-full items-center gap-2 px-3 text-sm">
        <WrenchIcon className="size-3.5" />
        <span>
          Tool: <b className="text-foreground">{toolName}</b>
        </span>
        {result !== undefined && <CheckIcon className="size-3.5 text-emerald-500" />}
        <ChevronDownIcon className="ml-auto size-3.5" />
      </CollapsibleTrigger>
      <CollapsibleContent className="px-3 pt-2">
        {argsText && (
          <pre className="bg-background/60 overflow-x-auto rounded-md p-2 text-xs">
            {argsText}
          </pre>
        )}
        {result !== undefined && (
          <pre className="bg-background/60 mt-2 overflow-x-auto rounded-md p-2 text-xs">
            {typeof result === "string" ? result : JSON.stringify(result, null, 2)}
          </pre>
        )}
      </CollapsibleContent>
    </Collapsible>
  );
};
