import type { IconProps, IconWeight } from '@phosphor-icons/react'
import {
  ArrowClockwise,
  ArrowLeft,
  ArrowRight,
  ArrowsLeftRight,
  Bell,
  BookOpen,
  Brain,
  Camera,
  CaretDown,
  CaretRight,
  CaretUp,
  ChartBar,
  ChatCircleDots,
  Check,
  CheckCircle,
  Clock,
  CreditCard,
  Eye,
  EyeSlash,
  FileText,
  GearSix,
  Headset,
  House,
  Info,
  List,
  ListChecks,
  LockKey,
  MagnifyingGlass,
  Microphone,
  Moon,
  PaperPlaneRight,
  PlusCircle,
  Receipt,
  ShieldCheck,
  SignOut,
  Sparkle,
  SquaresFour,
  Sun,
  Trash,
  UploadSimple,
  User,
  Wallet,
  Warning,
} from '@phosphor-icons/react'
import type { ComponentType } from 'react'

export type MobileIconName =
  | 'home'
  | 'spark'
  | 'chart'
  | 'user'
  | 'bell'
  | 'arrow'
  | 'back'
  | 'eye'
  | 'eye-off'
  | 'transfer'
  | 'receipt'
  | 'camera'
  | 'wallet'
  | 'shield'
  | 'memory'
  | 'tasks'
  | 'cards'
  | 'send'
  | 'clock'
  | 'settings'
  | 'logout'
  | 'refresh'
  | 'check'
  | 'check-circle'
  | 'menu'
  | 'chevron'
  | 'info'
  | 'grid'
  | 'plus'
  | 'voice'
  | 'headset'
  | 'chat'
  | 'sun'
  | 'moon'
  | 'lock'
  | 'warning'
  | 'file-text'
  | 'book'
  | 'search'
  | 'upload'
  | 'trash'
  | 'caret-down'
  | 'caret-up'

const ICONS: Record<MobileIconName, ComponentType<IconProps>> = {
  home: House,
  spark: Sparkle,
  chart: ChartBar,
  user: User,
  bell: Bell,
  arrow: ArrowRight,
  back: ArrowLeft,
  eye: Eye,
  'eye-off': EyeSlash,
  transfer: ArrowsLeftRight,
  receipt: Receipt,
  camera: Camera,
  wallet: Wallet,
  shield: ShieldCheck,
  memory: Brain,
  tasks: ListChecks,
  cards: CreditCard,
  send: PaperPlaneRight,
  clock: Clock,
  settings: GearSix,
  logout: SignOut,
  refresh: ArrowClockwise,
  check: Check,
  'check-circle': CheckCircle,
  menu: List,
  chevron: CaretRight,
  info: Info,
  grid: SquaresFour,
  plus: PlusCircle,
  voice: Microphone,
  headset: Headset,
  chat: ChatCircleDots,
  sun: Sun,
  moon: Moon,
  lock: LockKey,
  warning: Warning,
  'file-text': FileText,
  book: BookOpen,
  search: MagnifyingGlass,
  upload: UploadSimple,
  trash: Trash,
  'caret-down': CaretDown,
  'caret-up': CaretUp,
}

export function MobileIcon({
  name,
  size = 20,
  weight = 'regular',
  ...props
}: {
  name: MobileIconName
  size?: number
  weight?: IconWeight
} & Omit<IconProps, 'size' | 'weight'>) {
  const Icon = ICONS[name]
  return <Icon size={size} weight={weight} aria-hidden="true" {...props} />
}
