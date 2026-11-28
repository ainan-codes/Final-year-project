import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const badgeVariants = cva(
  "inline-flex items-center gap-1.5 rounded-md border px-2.5 py-0.5 text-xs font-medium transition-colors focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2",
  {
    variants: {
      variant: {
        default:
          "border-transparent bg-primary text-primary-foreground",
        secondary:
          "border-border bg-secondary text-secondary-foreground",
        destructive:
          "border-[#FECDCA] bg-[#FEF3F2] text-[#B42318] dark:border-red-900/60 dark:bg-red-950/50 dark:text-red-300",
        outline:
          "border-border bg-card text-foreground",
        success:
          "border-[#ABEFC6] bg-[#ECFDF3] text-[#067647] dark:border-emerald-900/60 dark:bg-emerald-950/50 dark:text-emerald-300",
        warning:
          "border-[#FEDF89] bg-[#FFFAEB] text-[#B54708] dark:border-amber-900/60 dark:bg-amber-950/50 dark:text-amber-300",
        info:
          "border-[#B2DDFF] bg-[#EFF8FF] text-[#175CD3] dark:border-sky-900/60 dark:bg-sky-950/50 dark:text-sky-300",
        clinical:
          "border-primary/25 bg-accent text-accent-foreground",
      },
    },
    defaultVariants: {
      variant: "default",
    },
  }
);

export interface BadgeProps
  extends React.HTMLAttributes<HTMLDivElement>,
    VariantProps<typeof badgeVariants> {}

function Badge({ className, variant, ...props }: BadgeProps) {
  return <div className={cn(badgeVariants({ variant }), className)} {...props} />;
}

export { Badge, badgeVariants };
