import {
  BookOpen, Clapperboard, Compass, Heart, Landmark, Mountain, Music2, Orbit, ScanSearch,
  Shield, Skull, Smile, Sparkles, Timer, WandSparkles, Zap,
} from 'lucide-react'
import type { GenreTheme } from '../contracts.generated'

const themes = {
  default: { label: '', icon: Sparkles },
  horror: { label: 'Ужасы', icon: Skull },
  animation: { label: 'Анимация', icon: Sparkles },
  'sci-fi': { label: 'Фантастика', icon: Orbit },
  fantasy: { label: 'Фэнтези', icon: WandSparkles },
  romance: { label: 'Романтика', icon: Heart },
  comedy: { label: 'Комедия', icon: Smile },
  action: { label: 'Боевик', icon: Zap },
  noir: { label: 'Нуар', icon: ScanSearch },
  sport: { label: 'Спорт', icon: Timer },
  drama: { label: 'Драма', icon: Clapperboard },
  documentary: { label: 'Документальный', icon: BookOpen },
  historical: { label: 'Исторический', icon: Landmark },
  music: { label: 'Музыка', icon: Music2 },
  adventure: { label: 'Приключения', icon: Compass },
  western: { label: 'Вестерн', icon: Mountain },
  war: { label: 'Военный', icon: Shield },
} satisfies Record<GenreTheme, { label: string; icon: typeof Sparkles }>

export function searchTheme(value: string | null | undefined): GenreTheme {
  return value && Object.hasOwn(themes, value) ? value as GenreTheme : 'default'
}

export function ThemeDecoration() {
  return <div className="theme-decoration" aria-hidden="true"><span /><span /></div>
}

export function ThemeLabel({ theme, genre }: { theme: GenreTheme; genre?: string }) {
  if (theme === 'default') return null
  const { icon: Icon, label } = themes[theme]
  return <p className="theme-label"><Icon size={16} aria-hidden="true" />{genre ?? label}</p>
}
