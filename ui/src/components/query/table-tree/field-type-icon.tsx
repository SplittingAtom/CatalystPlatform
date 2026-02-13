import {
  Type,
  Hash,
  Calendar,
  ToggleLeft,
  Clock,
  Binary,
  List,
  FileText,
} from "lucide-react";

export function FieldTypeIcon({ type }: { type: string }) {
  const normalizedType = type.toLowerCase();

  if (normalizedType.includes("string") || normalizedType.includes("varchar") || normalizedType.includes("char") || normalizedType.includes("text")) {
    return <Type className="h-3 w-3 text-green-500" />;
  }
  if (normalizedType.includes("int") || normalizedType.includes("long") || normalizedType.includes("short") || normalizedType.includes("decimal") || normalizedType.includes("float") || normalizedType.includes("double") || normalizedType.includes("number") || normalizedType.includes("numeric")) {
    return <Hash className="h-3 w-3 text-blue-500" />;
  }
  if (normalizedType.includes("timestamp") || normalizedType.includes("datetime")) {
    return <Clock className="h-3 w-3 text-purple-500" />;
  }
  if (normalizedType.includes("date")) {
    return <Calendar className="h-3 w-3 text-orange-500" />;
  }
  if (normalizedType.includes("bool")) {
    return <ToggleLeft className="h-3 w-3 text-pink-500" />;
  }
  if (normalizedType.includes("binary") || normalizedType.includes("bytes")) {
    return <Binary className="h-3 w-3 text-gray-500" />;
  }
  if (normalizedType.includes("array") || normalizedType.includes("list")) {
    return <List className="h-3 w-3 text-cyan-500" />;
  }
  return <FileText className="h-3 w-3 text-muted-foreground" />;
}
