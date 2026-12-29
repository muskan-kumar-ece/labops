/**
 * Deterministic semantic drift verifier between committed backend OpenAPI YAML
 * and committed frontend TypeScript API contracts (`lib/api/generated/v1.ts`).
 *
 * Uses the local pinned `openapi-typescript` generator to emit fresh TypeScript
 * declarations into an OS temp directory, normalizes both the generated and
 * committed ASTs with the official TypeScript Compiler API printer (stripping
 * comments, line-ending differences, and Prettier wrapping differences), and fails
 * non-zero whenever any path, operation, schema, enum, or property type drifts.
 */

import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import ts from "typescript";

const SCRIPT_DIR = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_ROOT = path.resolve(SCRIPT_DIR, "..");
const DEFAULT_SCHEMA_PATH = path.resolve(
  FRONTEND_ROOT,
  "..",
  "backend",
  "schema",
  "openapi-v1.yaml"
);
const DEFAULT_GENERATED_PATH = path.resolve(
  FRONTEND_ROOT,
  "lib",
  "api",
  "generated",
  "v1.ts"
);

export function normalizeTypeScriptAst(sourceText, virtualName = "v1.ts") {
  const sourceFile = ts.createSourceFile(
    virtualName,
    sourceText,
    ts.ScriptTarget.Latest,
    true,
    ts.ScriptKind.TS
  );
  const printer = ts.createPrinter({
    removeComments: true,
    newLine: ts.NewLineKind.LineFeed,
  });
  return {
    sourceFile,
    normalizedText: printer.printFile(sourceFile),
  };
}

function getPropertyKeyText(nameNode) {
  if (!nameNode) {
    return null;
  }
  if (ts.isStringLiteral(nameNode) || ts.isIdentifier(nameNode)) {
    return nameNode.text;
  }
  return nameNode.getText();
}

function collectInterfaceMemberTexts(sourceFile, interfaceName) {
  const map = new Map();
  const printer = ts.createPrinter({
    removeComments: true,
    newLine: ts.NewLineKind.LineFeed,
  });
  for (const stmt of sourceFile.statements) {
    if (ts.isInterfaceDeclaration(stmt) && stmt.name.text === interfaceName) {
      for (const member of stmt.members) {
        if (ts.isPropertySignature(member)) {
          const key = getPropertyKeyText(member.name);
          if (key) {
            map.set(key, printer.printNode(ts.EmitHint.Unspecified, member, sourceFile));
          }
        }
      }
    }
  }
  return map;
}

function collectComponentSchemaTexts(sourceFile) {
  const schemas = new Map();
  const printer = ts.createPrinter({
    removeComments: true,
    newLine: ts.NewLineKind.LineFeed,
  });
  for (const stmt of sourceFile.statements) {
    if (ts.isInterfaceDeclaration(stmt) && stmt.name.text === "components") {
      for (const member of stmt.members) {
        if (
          ts.isPropertySignature(member) &&
          getPropertyKeyText(member.name) === "schemas" &&
          member.type &&
          ts.isTypeLiteralNode(member.type)
        ) {
          for (const schemaMember of member.type.members) {
            if (ts.isPropertySignature(schemaMember)) {
              const key = getPropertyKeyText(schemaMember.name);
              if (key) {
                schemas.set(
                  key,
                  printer.printNode(ts.EmitHint.Unspecified, schemaMember, sourceFile)
                );
              }
            }
          }
        }
      }
    }
  }
  return schemas;
}

export function compareMemberMaps(expectedMap, actualMap) {
  const added = [];
  const removed = [];
  const modified = [];
  for (const [key, expectedVal] of expectedMap.entries()) {
    if (!actualMap.has(key)) {
      removed.push(key);
    } else if (actualMap.get(key) !== expectedVal) {
      modified.push(key);
    }
  }
  for (const key of actualMap.keys()) {
    if (!expectedMap.has(key)) {
      added.push(key);
    }
  }
  return {
    added: added.sort(),
    removed: removed.sort(),
    modified: modified.sort(),
  };
}

export function analyzeTypeScriptSchemaDrift(expectedSourceText, actualSourceText) {
  const expected = normalizeTypeScriptAst(expectedSourceText, "expected-v1.ts");
  const actual = normalizeTypeScriptAst(actualSourceText, "actual-v1.ts");
  if (expected.normalizedText === actual.normalizedText) {
    return {
      inSync: true,
      pathsDiff: { added: [], removed: [], modified: [] },
      operationsDiff: { added: [], removed: [], modified: [] },
      schemasDiff: { added: [], removed: [], modified: [] },
    };
  }
  return {
    inSync: false,
    pathsDiff: compareMemberMaps(
      collectInterfaceMemberTexts(expected.sourceFile, "paths"),
      collectInterfaceMemberTexts(actual.sourceFile, "paths")
    ),
    operationsDiff: compareMemberMaps(
      collectInterfaceMemberTexts(expected.sourceFile, "operations"),
      collectInterfaceMemberTexts(actual.sourceFile, "operations")
    ),
    schemasDiff: compareMemberMaps(
      collectComponentSchemaTexts(expected.sourceFile),
      collectComponentSchemaTexts(actual.sourceFile)
    ),
  };
}

export function generateFreshOpenApiTypeScript(schemaPath = DEFAULT_SCHEMA_PATH) {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "labops-openapi-ts-"));
  const outPath = path.join(tmpDir, "v1.ts");
  try {
    const cliEntry = path.resolve(
      FRONTEND_ROOT,
      "node_modules",
      "openapi-typescript",
      "bin",
      "cli.js"
    );
    execFileSync(process.execPath, [cliEntry, schemaPath, "-o", outPath], {
      cwd: FRONTEND_ROOT,
      stdio: ["ignore", "pipe", "pipe"],
      encoding: "utf8",
    });
    return fs.readFileSync(outPath, "utf8");
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
}

function formatDiffSummary(label, diff) {
  const lines = [];
  if (diff.removed.length > 0) {
    lines.push(`  - Missing in committed ${label}: ${diff.removed.join(", ")}`);
  }
  if (diff.added.length > 0) {
    lines.push(`  - Stale in committed ${label}: ${diff.added.join(", ")}`);
  }
  if (diff.modified.length > 0) {
    lines.push(`  - Signature mismatch in ${label}: ${diff.modified.join(", ")}`);
  }
  return lines;
}

export function verifyOpenApiTypeScriptDrift({
  schemaPath = DEFAULT_SCHEMA_PATH,
  generatedPath = DEFAULT_GENERATED_PATH,
} = {}) {
  if (!fs.existsSync(schemaPath)) {
    throw new Error(`OpenAPI schema file not found: ${schemaPath}`);
  }
  if (!fs.existsSync(generatedPath)) {
    throw new Error(`Generated TypeScript contract file not found: ${generatedPath}`);
  }
  const freshText = generateFreshOpenApiTypeScript(schemaPath);
  const committedText = fs.readFileSync(generatedPath, "utf8");
  return analyzeTypeScriptSchemaDrift(freshText, committedText);
}

const isEntrypoint =
  Boolean(process.argv[1]) &&
  import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href;

if (isEntrypoint) {
  try {
    const result = verifyOpenApiTypeScriptDrift();
    if (result.inSync) {
      console.log(
        "OpenAPI TypeScript contract check passed: lib/api/generated/v1.ts matches backend/schema/openapi-v1.yaml."
      );
      process.exit(0);
    }
    console.error(
      "ERROR: Semantic OpenAPI -> TypeScript contract drift detected between backend/schema/openapi-v1.yaml and frontend/lib/api/generated/v1.ts."
    );
    for (const line of [
      ...formatDiffSummary("paths", result.pathsDiff),
      ...formatDiffSummary("operations", result.operationsDiff),
      ...formatDiffSummary("components.schemas", result.schemasDiff),
    ]) {
      console.error(line);
    }
    console.error(
      "Fix: cd frontend && npm run api:generate && npx prettier --write lib/api/generated/v1.ts"
    );
    process.exit(1);
  } catch (error) {
    console.error(
      "ERROR: OpenAPI TypeScript contract check failed:",
      error instanceof Error ? error.message : String(error)
    );
    process.exit(1);
  }
}
