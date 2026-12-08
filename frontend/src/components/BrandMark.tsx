interface BrandMarkProps {
  size?: number;
  variant?: 'solid' | 'soft';
  withWordmark?: boolean;
}

/**
 * Analytics glyph: three ascending bars — a compact, subject-linked mark for a
 * data workbench. Reused in the top bar, the welcome hero and assistant avatars.
 */
export default function BrandMark({
  size = 30,
  variant = 'solid',
  withWordmark = true,
}: BrandMarkProps) {
  return (
    <span className="brand">
      <span
        className={`brand-glyph is-${variant}`}
        style={{ width: size, height: size, borderRadius: size * 0.3 }}
        aria-hidden
      >
        <svg viewBox="0 0 24 24" fill="none">
          <rect x="3.5" y="13.5" width="3.6" height="7" rx="1.2" fill="currentColor" opacity="0.65" />
          <rect x="10.2" y="9" width="3.6" height="11.5" rx="1.2" fill="currentColor" opacity="0.85" />
          <rect x="16.9" y="4" width="3.6" height="16.5" rx="1.2" fill="currentColor" />
        </svg>
      </span>
      {withWordmark && <span className="brand-word">Data Agent</span>}
    </span>
  );
}
