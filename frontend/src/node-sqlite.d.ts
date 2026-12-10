// Minimal Node 22.13+ runtime surface; this project still uses @types/node 20.
declare module 'node:sqlite' {
  export class DatabaseSync {
    constructor(path: string, options: {readOnly: boolean})
    exec(sql: string): void
    prepare(sql: string): {
      all(...params: string[]): Record<string, unknown>[]
      get(...params: string[]): Record<string, unknown> | undefined
    }
    close(): void
  }
}
