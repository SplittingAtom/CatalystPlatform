import type { QueryMode } from "../types";

export interface TableTreeProps {
  onTableClick?: (domain: string, database: string, table: string) => void;
  onTableDoubleClick?: (domain: string, database: string, table: string) => void;
  onGenerateQuery?: (query: string) => void;
  onFieldClick?: (domain: string, database: string, table: string, fieldName: string) => void;
  mode?: QueryMode;
  onModeChange?: (mode: QueryMode) => void;
  onImportComplete?: (tableIdentifier: string, rowCount: number) => void;
}

export interface TableMetaCache {
  [key: string]: {
    rowCount?: number;
    columnCount?: number;
    columns?: Array<{ name: string; type: string }>;
    loading: boolean;
  };
}
