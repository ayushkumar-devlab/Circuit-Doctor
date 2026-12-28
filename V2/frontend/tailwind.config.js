/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        bg: '#080C0B',
        surface: '#101614',
        'surface-raised': '#151D1A',
        border: 'rgba(255, 255, 255, 0.08)',
        text: '#EDF5F1',
        'text-muted': '#93A39C',
        primary: '#3DF58A',
        info: '#38BDF8',
        warning: '#FBBF24',
        danger: '#F87171',
        neutral: '#64748B',
      },
      fontFamily: {
        display: ['"JetBrains Mono"', 'monospace'],
        heading: ['"Space Grotesk"', 'Inter', 'system-ui', 'sans-serif'],
        sans: ['Inter', 'system-ui', 'sans-serif'],
        mono: ['"JetBrains Mono"', 'monospace'],
      },
      borderRadius: {
        none: '0px',
        sm: '8px',
        md: '12px',
        lg: '14px',
        xl: '16px',
      },
    },
  },
  plugins: [],
}
