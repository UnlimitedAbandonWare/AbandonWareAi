export const dynamic = "force-dynamic";

const HMR_MARKER = "ops-preview-hmr-marker-v1";

export default function OpsPreviewPage() {
  return (
    <main data-hmr-marker={HMR_MARKER}>
      <section aria-labelledby="ops-preview-title">
        <p data-testid="ops-preview-hmr-marker">{HMR_MARKER}</p>
        <h1 id="ops-preview-title">Ops preview</h1>
        <p>Isolated Next.js preview route for HMR smoke testing.</p>
      </section>
    </main>
  );
}
