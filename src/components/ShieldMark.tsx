import { motion } from 'framer-motion'

/** Brand mark. With `draw`, the outline and the check stroke themselves in once. */
export default function ShieldMark({ size = 24, draw = false }: { size?: number; draw?: boolean }) {
  const stroke = { fill: 'none', strokeWidth: 1.7, strokeLinecap: 'round' as const, strokeLinejoin: 'round' as const }
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" className="shield-mark">
      <motion.path
        d="M12 2.6 4.6 5.4v6c0 4.8 3.2 8.3 7.4 9.9 4.2-1.6 7.4-5.1 7.4-9.9v-6z"
        stroke="currentColor"
        {...stroke}
        initial={draw ? { pathLength: 0 } : false}
        animate={{ pathLength: 1 }}
        transition={{ duration: 1.1, ease: 'easeInOut' }}
      />
      <motion.path
        d="m8.6 12.2 2.4 2.4 4.4-4.8"
        stroke="var(--copper-2)"
        {...stroke}
        initial={draw ? { pathLength: 0 } : false}
        animate={{ pathLength: 1 }}
        transition={{ duration: 0.6, delay: draw ? 0.9 : 0, ease: 'easeOut' }}
      />
    </svg>
  )
}
