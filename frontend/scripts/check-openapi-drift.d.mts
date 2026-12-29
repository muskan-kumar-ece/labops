export interface DriftDiff {
  added: string[];
  removed: string[];
  modified: string[];
}

export interface TypeScriptDriftReport {
  inSync: boolean;
  pathsDiff: DriftDiff;
  operationsDiff: DriftDiff;
  schemasDiff: DriftDiff;
}

export function normalizeTypeScriptAst(
  sourceText: string,
  virtualName?: string
): { normalizedText: string };

export function generateFreshOpenApiTypeScript(schemaPath?: string): string;

export function analyzeTypeScriptSchemaDrift(
  expectedSourceText: string,
  actualSourceText: string
): TypeScriptDriftReport;

export function verifyOpenApiTypeScriptDrift(options?: {
  schemaPath?: string;
  generatedPath?: string;
}): TypeScriptDriftReport;
