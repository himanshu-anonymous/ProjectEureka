'use client';

import React from 'react';

export default function LoginLoading() {
  return (
    <div className="min-h-screen w-screen bg-slate-900 flex flex-col items-center justify-center p-6 space-y-3">
      <div className="w-10 h-10 rounded-full border-2 border-amber-400/30 border-t-amber-400 animate-spin" />
      <p className="text-xs font-medium text-slate-400 tracking-wide">
        Loading Maha Connect Centre Authentication...
      </p>
    </div>
  );
}
