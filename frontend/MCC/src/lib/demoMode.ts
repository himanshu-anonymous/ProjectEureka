/** Sample fixtures are served only when this flag is set, and always marked with source 'demo'. */
export function isDemoDataEnabled(): boolean {
  return process.env.NEXT_PUBLIC_MCC_DEMO_DATA === 'true';
}
