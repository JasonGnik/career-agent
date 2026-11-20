/** Pip's folded paper corner and cheeks scale with the body. Chat uses a simpler silhouette. */
export function Pip({ small = false }: { small?: boolean }) {
  if (small) return <span className="pip-small" aria-hidden="true"><i /><i /></span>;
  return (
    <span className="pip" aria-hidden="true">
      <span className="pip-body" /><i className="pip-fold" />
      <span className="pip-eyes" /><span className="pip-cheeks" />
    </span>
  );
}
