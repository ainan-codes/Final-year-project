import { Button } from "./button";

export function ListNavigation({ skip, limit, total, onChange }: {
  skip: number;
  limit: number;
  total: number;
  onChange: (offset: number) => void;
}) {
  if (total <= limit && skip === 0) return null;
  return (
    <nav aria-label="Result pages" className="flex items-center justify-end gap-3 text-sm">
      <span>{total ? Math.min(skip + 1, total) : 0}–{Math.min(skip + limit, total)} of {total}</span>
      <Button variant="outline" size="sm" disabled={skip === 0} onClick={() => onChange(Math.max(0, skip - limit))}>Previous</Button>
      <Button variant="outline" size="sm" disabled={skip + limit >= total} onClick={() => onChange(skip + limit)}>Next</Button>
    </nav>
  );
}

export function LoadError({ label, retry }: { label: string; retry: () => void }) {
  return (
    <div role="alert" className="flex items-center justify-between gap-3 rounded-lg border bg-card p-4">
      <span>Could not load {label}.</span>
      <Button size="sm" variant="outline" onClick={retry}>Retry</Button>
    </div>
  );
}
