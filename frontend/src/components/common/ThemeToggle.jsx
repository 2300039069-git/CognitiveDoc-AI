import React from 'react';
import { Sun, Moon } from 'lucide-react';
import { useTheme } from '../../context/ThemeContext';

export default function ThemeToggle({ className = '' }) {
  const { theme, toggleTheme } = useTheme();

  return (
    <button
      onClick={toggleTheme}
      type="button"
      className={`relative inline-flex items-center gap-2 px-3 py-1.5 rounded-2xl border transition-all duration-300 group shadow-sm ${
        theme === 'dark'
          ? 'bg-slate-900/90 border-slate-800 text-amber-400 hover:bg-slate-800 hover:border-slate-700'
          : 'bg-white border-slate-200 text-indigo-600 hover:bg-slate-50 hover:border-slate-300'
      } ${className}`}
      title={`Current: ${theme.toUpperCase()} Theme (Click to switch)`}
      aria-label="Toggle theme"
    >
      <div className="relative w-4 h-4 flex items-center justify-center">
        {theme === 'dark' ? (
          <Moon className="w-4 h-4 text-amber-400 transform transition-transform duration-300 group-hover:-rotate-12" />
        ) : (
          <Sun className="w-4 h-4 text-amber-500 transform transition-transform duration-300 group-hover:rotate-45" />
        )}
      </div>

      <span className="text-xs font-bold font-mono capitalize select-none">
        {theme === 'dark' ? (
          <span className="text-slate-200">Dark</span>
        ) : (
          <span className="text-slate-800">Light</span>
        )}
      </span>
    </button>
  );
}
