/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        canvas: 'var(--bg-canvas)',
        surface: 'var(--bg-surface)',
        subtle: 'var(--bg-subtle)',
        ink: {
          primary: 'var(--ink-primary)',
          secondary: 'var(--ink-secondary)',
          muted: 'var(--ink-muted)',
        },
        brand: {
          navy: 'var(--brand-navy)',
          primary: 'var(--brand-primary)',
          soft: 'var(--brand-soft)',
        },
        webank: {
          50: 'var(--brand-soft)',
          100: '#d9e3ff',
          200: '#b6c8ff',
          300: '#8aa6ff',
          400: '#5a7dfb',
          500: 'var(--brand-primary)',
          600: 'var(--brand-primary)',
          700: 'var(--brand-primary-hover)',
          800: 'var(--brand-navy)',
          900: 'var(--brand-navy)',
        },
      },
      fontFamily: {
        sans: ['"IBM Plex Sans"', '"PingFang SC"', '"Noto Sans SC"', '"Microsoft YaHei"', 'system-ui', 'sans-serif'],
      },
      boxShadow: {
        card: 'var(--shadow-card)',
        float: 'var(--shadow-float)',
      },
    },
  },
  plugins: [],
}
