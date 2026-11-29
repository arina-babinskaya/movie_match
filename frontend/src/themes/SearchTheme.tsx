import {
  BookOpen, Clapperboard, Compass, Heart, Landmark, Mountain, Music2, Orbit, ScanSearch,
  Shield, Skull, Smile, Sparkles, Sun, Timer, WandSparkles, Zap,
} from 'lucide-react'
import type { GenreTheme } from '../contracts.generated'
import { messages } from '../locale'

const themes = {
  default: Sparkles,
  horror: Skull,
  animation: Sparkles,
  family: Sun,
  'sci-fi': Orbit,
  fantasy: WandSparkles,
  romance: Heart,
  comedy: Smile,
  action: Zap,
  noir: ScanSearch,
  sport: Timer,
  drama: Clapperboard,
  documentary: BookOpen,
  historical: Landmark,
  music: Music2,
  adventure: Compass,
  western: Mountain,
  war: Shield,
} satisfies Record<GenreTheme, typeof Sparkles>

export function supportedTheme(value: string | null | undefined): GenreTheme {
  return value && Object.hasOwn(themes, value) ? value as GenreTheme : 'default'
}

export function ThemeDecoration({ theme, variant }: { theme: GenreTheme; variant?: 'detail' }) {
  const Symbol = themes[theme]
  return <div className={variant ? `theme-decoration theme-decoration--${variant}` : 'theme-decoration'} aria-hidden="true">
    <span /><span /><Symbol className="theme-emblem" strokeWidth={.65} />
  </div>
}

export function ThemeLabel({ theme, genre }: { theme: GenreTheme; genre?: string }) {
  if (theme === 'default') return null
  const Icon = themes[theme]
  return <p className="theme-label"><Icon size={16} aria-hidden="true" />{genre ?? messages.theme[theme]}</p>
}
