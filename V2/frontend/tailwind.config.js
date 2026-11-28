/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        bg: '#0A0F0D',
        surface: '#111916',
        'surface-raised': '#18221E',
        border: '#2A3A33',
        text: '#E6EFEA',
        'text-muted': '#8FA69B',
        primary: '#4ADE80',
        info: '#38BDF8',
        warning: '#FBBF24',
        danger: '#F87171',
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
