import type { Metadata, Viewport } from 'next';
import Script from 'next/script';
import './globals.css';

export const metadata: Metadata = {
  title: 'Maha Connect Centre — DGIPR, Government of Maharashtra',
  description: 'State Information Operations & Performance Dashboard',
  icons: {
    icon: [
      { url: '/MAHAGOV_ICON.svg', type: 'image/svg+xml' },
      { url: '/icon.svg', type: 'image/svg+xml' },
    ],
    shortcut: '/MAHAGOV_ICON.svg',
    apple: '/MAHAGOV_ICON.svg',
  },
};

export const viewport: Viewport = {
  width: 'device-width',
  initialScale: 1,
  maximumScale: 1,
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body className="w-full h-full min-h-screen bg-page text-content-primary antialiased overflow-hidden" suppressHydrationWarning>
        <Script
          id="jquery-shim"
          strategy="beforeInteractive"
          dangerouslySetInnerHTML={{
            __html: `(function(){var j=function(a){if(typeof a==='function'){if(document.readyState!=='loading')a();else document.addEventListener('DOMContentLoaded',a);}return j;};var noop=function(){return j;};var methods=['ready','bind','unbind','on','off','one','trigger','each','map','find','filter','closest','parent','children','eq','first','last','css','attr','prop','data','val','html','text','addClass','removeClass','toggleClass','hasClass','hide','show','remove','append','prepend','empty'];j.fn=j.prototype={};for(var i=0;i<methods.length;i++){j[methods[i]]=j.fn[methods[i]]=noop;}j.extend=Object.assign||function(t){return t;};j.ajax=function(){return Promise.resolve({});};window.jQuery=window.$=j;try{globalThis.jQuery=globalThis.$=j;}catch(e){}})();`,
          }}
        />
        {children}
      </body>
    </html>
  );
}
