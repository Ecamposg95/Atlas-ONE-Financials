/** Punto que avisa que hay novedades sin leer. El texto para lectores de pantalla va aparte. */
export function UnseenDot({ className = '' }: { className?: string }) {
  return (
    <span className={`inline-block h-2 w-2 shrink-0 rounded-full bg-accent ${className}`} aria-hidden />
  )
}
