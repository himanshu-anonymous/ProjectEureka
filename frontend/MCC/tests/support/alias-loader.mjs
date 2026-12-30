import { existsSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';

const src = new URL('../../src/', import.meta.url);

/** Resolves `@/` and extensionless imports the way Next.js does, so node:test can import route handlers. */
export async function resolve(specifier, context, next) {
  const base = specifier.startsWith('@/')
    ? new URL(specifier.slice(2), src)
    : specifier.startsWith('.') && context.parentURL && new URL(specifier, context.parentURL);
  if (base) {
    const file = ['.ts', '.tsx', '/index.ts'].map((extension) => new URL(base.href + extension)).find((url) => existsSync(url));
    return next(file?.href ?? base.href, context);
  }
  return next(specifier === 'next/server' ? 'next/server.js' : specifier, context);
}

export async function load(url, context, next) {
  if (!url.startsWith(src.href) || !/\.tsx?$/.test(url)) return next(url, context);
  const { outputText } = ts.transpileModule(await readFile(fileURLToPath(url), 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
  });
  return { format: 'module', source: outputText, shortCircuit: true };
}
