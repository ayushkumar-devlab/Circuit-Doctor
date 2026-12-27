/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        bg: '#F8FAFC',
        surface: '#FFFFFF',
        'surface-raised': '#F1F5F9',
        border: '#D8E0EA',
        text: '#172033',
        'text-muted': '#536174',
        primary: '#166534',
        info: '#0369A1',
        warning: '#92400E',
        danger: '#B91C1C',
        neutral: '#64748B',
      },
      fontFamily: {
        display: ['Silkscreen', 'monospace'],
        sans: ['Inter', 'system-ui', 'sans-serif'],
        mono: ['"JetBrains Mono"', 'monospace'],
      },
      borderRadius: {
        none: '0px',
        sm: '2px',
        md: '4px',
      },
    },
  },
  plugins: [],
}
