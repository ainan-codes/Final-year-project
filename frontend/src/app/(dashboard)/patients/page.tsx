"use client";

import { useState, useEffect } from "react";
import { ListNavigation, LoadError } from "@/components/ui/list-navigation";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { usePatients } from "@/hooks/usePatients";
import { useDebounce } from "@/hooks/useDebounce";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Search,
  UserPlus,
  User,
  Phone,
  Calendar,
  Mic,
  LayoutGrid,
  List,
  Eye,
  Filter,
  AlertTriangle,
} from "lucide-react";
import { formatPhone, getInitials, calculateAge } from "@/lib/utils";

export default function PatientsPage() {
  const searchParams = useSearchParams();
  const initialSearch = searchParams.get("search") || "";
  const [search, setSearch] = useState(initialSearch);
  const [status, setStatus] = useState<string>("all");
  const [viewMode, setViewMode] = useState<"grid" | "table">("table");
  const [skip, setSkip] = useState(0);
  const limit = 25;
  const debouncedSearch = useDebounce(search, 250);

  useEffect(() => {
    const param = searchParams.get("search") || "";
    setSearch(param);
    setSkip(0);
  }, [searchParams]);

  const { data, isLoading, isError, refetch } = usePatients({
    search: debouncedSearch || undefined,
    status,
    skip,
    limit,
  });

  const filteredPatients = data?.results;

  return (
    <div className="space-y-6 pb-12">
      {/* Page Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 p-6 rounded-xl bg-card border border-border shadow-paper">
        <div>
          <p className="text-xs font-semibold uppercase tracking-wider text-primary">
            Clinic Directory
          </p>
          <h1 className="text-2xl font-bold tracking-tight text-foreground mt-0.5">
            Patient Registry
          </h1>
          <p className="text-sm text-muted-foreground mt-0.5">
            Electronic health charts, known allergies, chronic conditions, and visit history
          </p>
        </div>

        <Button variant="default" asChild className="font-semibold">
          <Link href="/patients/new">
            <UserPlus className="mr-2 h-4 w-4" aria-hidden="true" />
            Register Patient
          </Link>
        </Button>
      </div>

      {/* Filter & View Bar */}
      <div className="flex flex-col md:flex-row items-center justify-between gap-4">
        <div className="flex flex-1 items-center gap-3 w-full max-w-lg">
          <div className="relative flex-1">
            <Search
              className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground"
              aria-hidden="true"
            />
            <Input
              placeholder="Search by name, phone, or patient ID..."
              value={search}
              onChange={(e) => { setSkip(0); setSearch(e.target.value); }}
              className="pl-9 h-10 bg-card"
              aria-label="Search patients"
            />
          </div>

          <Select value={status} onValueChange={(value) => { setSkip(0); setStatus(value); }}>
            <SelectTrigger className="w-36 h-10 bg-card text-xs font-medium">
              <Filter className="mr-2 h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
              <SelectValue placeholder="Status" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All Status</SelectItem>
              <SelectItem value="active">Active</SelectItem>
              <SelectItem value="inactive">Inactive</SelectItem>
              <SelectItem value="archived">Archived</SelectItem>
            </SelectContent>
          </Select>
        </div>

        <div className="flex items-center gap-3 w-full md:w-auto justify-between md:justify-end">
          {!isLoading && (
            <span className="text-xs font-medium text-muted-foreground tabular-nums">
              {data?.total ?? 0} records
            </span>
          )}

          <div className="flex items-center rounded-lg border border-border bg-card p-1">
            <button
              type="button"
              onClick={() => setViewMode("table")}
              className={`p-1.5 rounded-md transition-colors ${viewMode === "table"
                ? "bg-primary text-primary-foreground"
                : "text-muted-foreground hover:text-foreground"
                }`}
              title="Table view"
              aria-label="Switch to table view"
            >
              <List className="h-4 w-4" aria-hidden="true" />
            </button>
            <button
              type="button"
              onClick={() => setViewMode("grid")}
              className={`p-1.5 rounded-md transition-colors ${viewMode === "grid"
                ? "bg-primary text-primary-foreground"
                : "text-muted-foreground hover:text-foreground"
                }`}
              title="Card grid view"
              aria-label="Switch to card grid view"
            >
              <LayoutGrid className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
        </div>
      </div>

      {/* Patient Records */}
      {isError ? <LoadError label="patients" retry={refetch} /> : isLoading ? (
        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
          {[...Array(6)].map((_, i) => (
            <Skeleton key={i} className="h-40 rounded-xl" />
          ))}
        </div>
      ) : !filteredPatients || filteredPatients.length === 0 ? (
        <Card className="p-12 text-center border-dashed">
          <User className="h-10 w-10 text-muted-foreground mx-auto mb-3 opacity-50" aria-hidden="true" />
          <h3 className="text-base font-semibold text-foreground">No patients found</h3>
          <p className="text-sm text-muted-foreground max-w-sm mx-auto mt-1 mb-5">
            {search
              ? `No patient charts matched "${search}".`
              : "Register your first patient to begin consultation charting."}
          </p>
          <Button asChild variant="default">
            <Link href="/patients/new">
              <UserPlus className="mr-2 h-4 w-4" aria-hidden="true" />
              Register Patient
            </Link>
          </Button>
        </Card>
      ) : viewMode === "grid" ? (
        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
          {filteredPatients.map((patient) => {
            const age = patient.date_of_birth ? calculateAge(patient.date_of_birth) : null;

            return (
              <Card
                key={patient.id}
                className="p-5 hover:border-primary/40 flex flex-col justify-between"
              >
                <div>
                  <div className="flex items-start justify-between gap-3">
                    <div className="flex items-center gap-3 min-w-0">
                      <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg bg-accent text-primary text-sm font-semibold">
                        {getInitials(`${patient.first_name} ${patient.last_name}`)}
                      </div>
                      <div className="min-w-0">
                        <Link
                          href={`/patients/${patient.id}`}
                          className="font-semibold text-base text-foreground hover:text-primary block truncate"
                        >
                          {patient.first_name} {patient.last_name}
                        </Link>
                        <p className="text-xs font-mono text-muted-foreground mt-0.5 tabular-nums">
                          {patient.patient_id}
                        </p>
                      </div>
                    </div>
                    <Badge
                      variant={patient.status === "active" ? "success" : "secondary"}
                      className="text-[11px]"
                    >
                      {patient.status}
                    </Badge>
                  </div>

                  <div className="grid grid-cols-2 gap-2 mt-4 text-xs text-muted-foreground">
                    <div className="flex items-center gap-1.5 truncate">
                      <Calendar className="h-3.5 w-3.5 text-primary shrink-0" aria-hidden="true" />
                      <span className="tabular-nums">
                        {age !== null ? `${age} yrs` : "Age N/A"}
                        {patient.gender ? ` • ${patient.gender}` : ""}
                      </span>
                    </div>
                    <div className="flex items-center gap-1.5 truncate font-mono tabular-nums">
                      <Phone className="h-3.5 w-3.5 text-primary shrink-0" aria-hidden="true" />
                      <span>{formatPhone(patient.phone_primary)}</span>
                    </div>
                  </div>

                  {((patient.allergies && patient.allergies.length > 0) ||
                    (patient.chronic_conditions && patient.chronic_conditions.length > 0)) && (
                      <div className="flex flex-wrap gap-1.5 mt-3 pt-3 border-t border-border">
                        {patient.allergies?.map((a, i) => (
                          <Badge key={`a-${i}`} variant="destructive" className="text-[10px]">
                            <AlertTriangle className="h-3 w-3" aria-hidden="true" />
                            {a}
                          </Badge>
                        ))}
                        {patient.chronic_conditions?.map((c, i) => (
                          <Badge key={`c-${i}`} variant="warning" className="text-[10px]">
                            {c}
                          </Badge>
                        ))}
                      </div>
                    )}
                </div>

                <div className="flex items-center justify-between pt-4 mt-4 border-t border-border">
                  <Button variant="ghost" size="sm" asChild className="text-xs h-8 px-2.5">
                    <Link href={`/patients/${patient.id}`}>
                      <Eye className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                      Open Chart
                    </Link>
                  </Button>

                  <Button size="sm" variant="default" asChild className="text-xs h-8 px-3">
                    <Link href={`/recording?patient=${patient.id}`}>
                      <Mic className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                      Consult
                    </Link>
                  </Button>
                </div>
              </Card>
            );
          })}
        </div>
      ) : (
        <Card className="overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="bg-muted/60 border-b border-border text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                <tr>
                  <th className="py-3 px-5">Patient</th>
                  <th className="py-3 px-4">Age / Sex</th>
                  <th className="py-3 px-4">Phone</th>
                  <th className="py-3 px-4">Allergies &amp; Conditions</th>
                  <th className="py-3 px-4">Status</th>
                  <th className="py-3 px-5 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {filteredPatients.map((patient) => {
                  const age = patient.date_of_birth ? calculateAge(patient.date_of_birth) : null;
                  return (
                    <tr key={patient.id} className="hover:bg-muted/35 transition-colors">
                      <td className="py-3 px-5">
                        <Link
                          href={`/patients/${patient.id}`}
                          className="font-semibold text-foreground hover:text-primary block"
                        >
                          {patient.first_name} {patient.last_name}
                        </Link>
                        <span className="text-xs font-mono text-muted-foreground tabular-nums">
                          {patient.patient_id}
                        </span>
                      </td>
                      <td className="py-3 px-4 text-xs text-muted-foreground tabular-nums capitalize">
                        {age !== null ? `${age} yrs` : "N/A"} • {patient.gender || "—"}
                        {patient.blood_group ? ` • ${patient.blood_group}` : ""}
                      </td>
                      <td className="py-3 px-4 text-xs text-foreground font-mono tabular-nums">
                        {formatPhone(patient.phone_primary)}
                      </td>
                      <td className="py-3 px-4">
                        <div className="flex flex-wrap gap-1 max-w-xs">
                          {patient.allergies?.slice(0, 2).map((a, i) => (
                            <Badge key={`a-${i}`} variant="destructive" className="text-[10px]">
                              {a}
                            </Badge>
                          ))}
                          {patient.chronic_conditions?.slice(0, 2).map((c, i) => (
                            <Badge key={`c-${i}`} variant="warning" className="text-[10px]">
                              {c}
                            </Badge>
                          ))}
                          {!patient.allergies?.length && !patient.chronic_conditions?.length && (
                            <span className="text-xs text-muted-foreground">None logged</span>
                          )}
                        </div>
                      </td>
                      <td className="py-3 px-4">
                        <Badge
                          variant={patient.status === "active" ? "success" : "secondary"}
                          className="text-[11px]"
                        >
                          {patient.status}
                        </Badge>
                      </td>
                      <td className="py-3 px-5 text-right">
                        <div className="flex items-center justify-end gap-2">
                          <Button size="sm" variant="ghost" asChild className="h-8 text-xs">
                            <Link href={`/patients/${patient.id}`}>
                              <Eye className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                              Chart
                            </Link>
                          </Button>
                          <Button size="sm" variant="default" asChild className="h-8 text-xs">
                            <Link href={`/recording?patient=${patient.id}`}>
                              <Mic className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                              Consult
                            </Link>
                          </Button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </Card>
      )}
      {data && <ListNavigation skip={skip} limit={limit} total={data.total} onChange={setSkip} />}
    </div>
  );
}
