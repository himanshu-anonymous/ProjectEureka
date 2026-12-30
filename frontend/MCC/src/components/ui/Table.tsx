import React from 'react';
import { cn } from '@/utils/cn';

export interface TableContainerProps extends React.HTMLAttributes<HTMLDivElement> {
  maxHeightClass?: string;
}

export const TableContainer: React.FC<TableContainerProps> = ({
  maxHeightClass,
  className,
  children,
  ...props
}) => (
  <div
    className={cn(
      'w-full overflow-x-auto',
      maxHeightClass && `${maxHeightClass} overflow-y-auto scrollbar-thin`,
      className
    )}
    {...props}
  >
    {children}
  </div>
);

export const Table: React.FC<React.TableHTMLAttributes<HTMLTableElement>> = ({
  className,
  children,
  ...props
}) => (
  <table className={cn('w-full text-left border-collapse text-xs', className)} {...props}>
    {children}
  </table>
);

export const TableHead: React.FC<React.HTMLAttributes<HTMLTableSectionElement>> = ({
  className,
  children,
  ...props
}) => (
  <thead
    className={cn(
      'bg-[var(--bg-surface-secondary)] text-[var(--text-secondary)] border-b border-[var(--border-subtle)] text-[10px] uppercase tracking-wider font-semibold',
      className
    )}
    {...props}
  >
    {children}
  </thead>
);

export const TableHeaderCell: React.FC<React.ThHTMLAttributes<HTMLTableCellElement>> = ({
  scope = 'col',
  className,
  children,
  ...props
}) => (
  <th scope={scope} className={cn('py-2 px-2.5 whitespace-nowrap', className)} {...props}>
    {children}
  </th>
);

export const TableBody: React.FC<React.HTMLAttributes<HTMLTableSectionElement>> = ({
  className,
  children,
  ...props
}) => (
  <tbody className={cn('divide-y divide-[var(--border-subtle)]', className)} {...props}>
    {children}
  </tbody>
);

export const TableCell: React.FC<React.TdHTMLAttributes<HTMLTableCellElement>> = ({
  className,
  children,
  ...props
}) => (
  <td className={cn('py-2 px-2.5 text-[var(--text-primary)]', className)} {...props}>
    {children}
  </td>
);
