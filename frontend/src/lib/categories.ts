/** Subcategorías de un nivel (L3-5): cada hija va justo debajo de su padre.
 *
 *  Un `<select>` nativo no deja elegir el título de un `<optgroup>`, y el padre
 *  también se puede elegir; por eso las hijas van sangradas bajo el padre en
 *  lugar de agrupadas. El sangrado usa espacios no separables: el navegador
 *  colapsa los espacios normales al inicio de una opción. */

interface CategoryLike {
  id: string
  name: string
  parent_id?: string | null
}

const INDENT = '   ↳ '

/** Padres en orden alfabético, cada uno seguido de sus hijas. Una hija cuyo
 *  padre no viene en la lista (p. ej. sólo las activas) se queda en primer nivel. */
export function orderCategories<T extends CategoryLike>(items: T[]): { category: T; child: boolean }[] {
  const ids = new Set(items.map((item) => item.id))
  const byName = (a: T, b: T) => a.name.localeCompare(b.name, 'es')
  const roots = items.filter((item) => !item.parent_id || !ids.has(item.parent_id)).sort(byName)
  const rows: { category: T; child: boolean }[] = []
  for (const root of roots) {
    rows.push({ category: root, child: false })
    for (const child of items.filter((item) => item.parent_id === root.id).sort(byName)) {
      rows.push({ category: child, child: true })
    }
  }
  return rows
}

/** Opciones para un selector de categoría, con las hijas sangradas bajo su padre. */
export function categoryOptions<T extends CategoryLike>(
  items: T[] | undefined,
  label: (category: T) => string = (category) => category.name,
): { value: string; label: string }[] {
  return orderCategories(items ?? []).map(({ category, child }) => ({
    value: category.id,
    label: child ? `${INDENT}${label(category)}` : label(category),
  }))
}
