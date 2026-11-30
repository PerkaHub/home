import { readFileSync, writeFileSync } from "node:fs";
import Ajv2020 from "ajv/dist/2020.js";
import addFormats from "ajv-formats";
import standaloneCode from "ajv/dist/standalone/index.js";

const doc = new URL("../../docs/api/openapi.yaml", import.meta.url);
const out = new URL("../src/schemas.generated.js", import.meta.url);
const spec = JSON.parse(readFileSync(doc, "utf8"));
const operations = [
  "login",
  "refresh",
  "currentAccount",
  "acceptInvitation",
  "listCharges",
  "listReports",
  "listAttempts",
  "getAttempt",
  "createQuote",
  "createAttempt",
];

function convert(schema) {
  if (Array.isArray(schema)) return schema.map(convert);
  if (schema === null || typeof schema !== "object") return schema;
  const result = {};
  for (const [name, value] of Object.entries(schema)) {
    if (name === "$ref")
      result[name] = value.replace("#/components/schemas/", "#/$defs/");
    else if (
      name !== "enum" ||
      !schema.description?.startsWith("Расширяемое перечисление")
    )
      result[name] = convert(value);
  }
  return result;
}

const definitions = convert(spec.components.schemas);
const output = {};
for (const routes of Object.values(spec.paths)) {
  for (const route of Object.values(routes)) {
    if (!operations.includes(route.operationId)) continue;
    const response = Object.entries(route.responses).find(
      ([status, value]) =>
        status.startsWith("2") && value.content?.["application/json"],
    );
    if (!response) throw Error("Нет ответа " + route.operationId);
    output[route.operationId] = convert(
      response[1].content["application/json"].schema,
    );
  }
}
if (Object.keys(output).length !== operations.length)
  throw Error("Неполный контракт клиента");
const ajv = new Ajv2020({ strict: false, code: { source: true, esm: true } });
addFormats(ajv);
const exported = {};
for (const [name, response] of Object.entries(output)) {
  const id = "urn:domprozrachno:schema:" + name;
  ajv.addSchema({ ...response, $defs: definitions, $id: id });
  exported[name] = id;
}
const compiled = standaloneCode(ajv, exported)
  .replaceAll(
    'require("ajv-formats/dist/formats").fullFormats',
    "formats.fullFormats",
  )
  .replaceAll(
    'require("ajv-formats/dist/formats").fastFormats',
    "formats.fastFormats",
  )
  .replaceAll('require("ajv/dist/runtime/ucs2length").default', "ucs2Length");
if (compiled.includes("require("))
  throw Error("Обнаружена зависимость CommonJS в схеме клиента");
const source =
  "// Сгенерировано из docs/api/openapi.yaml. Изменения вносятся в OpenAPI.\n" +
  (compiled.includes("formats.")
    ? 'import * as formats from "ajv-formats/dist/formats.js";\n'
    : "") +
  (compiled.includes("ucs2Length")
    ? 'import importedLength from "ajv/dist/runtime/ucs2length.js";\nconst ucs2Length = typeof importedLength === "function" ? importedLength : importedLength.default;\n'
    : "") +
  compiled +
  "\n";
if (process.argv.includes("--check")) {
  if (readFileSync(out, "utf8") !== source)
    throw Error("Схемы клиента расходятся с OpenAPI");
} else writeFileSync(out, source);
