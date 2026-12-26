import { apiRequestRaw, DISTRICT_FEED_TIMEOUT_MS } from '@/api/client';
import { create } from 'zustand';
import { UserRole, Language, DistrictData, IncidentData, OCRRecord, AuthUser } from '@/types/dashboard';
import type { DataSource } from '@/lib/backendClient';

export type FeedSource = DataSource | 'loading';

/** Reads one feed. Any failure clears the data, so an old or partial figure is never left on screen. */
async function loadFeed<T>(url: string): Promise<{ data: T[]; source: DataSource }> {
  try {
    const res = await apiRequestRaw(url, { cache: 'no-store', retries: 0, timeoutMs: DISTRICT_FEED_TIMEOUT_MS });
    const result = await res.json();
    if (res.ok && result.success && Array.isArray(result.data)) {
      return { data: result.data, source: result.source === 'demo' ? 'demo' : 'live_backend' };
    }
  } catch (err) {
    console.warn(`Failed to fetch ${url}:`, err);
  }
  return { data: [], source: 'unavailable' };
}

interface ToastNotification {
  message: string;
  type: 'success' | 'error' | 'info';
}

interface DashboardStore {
  // Authentication & Session (JWT with 12h TTL)
  isAuthenticated: boolean;
  authInitialized: boolean;
  currentUser: AuthUser | null;
  authToken: string | null;
  userRole: UserRole;
  login: (user: AuthUser, token?: string) => void;
  logout: () => Promise<void>;
  checkAuth: () => Promise<void>;
  setUserRole: (role: UserRole) => void;

  // Navigation & Localization
  selectedNav: string;
  setSelectedNav: (nav: string) => void;
  language: Language;
  setLanguage: (lang: Language) => void;

  // Filters & State
  selectedDivision: string;
  setSelectedDivision: (division: string) => void;
  selectedPeriod: string;
  setSelectedPeriod: (period: string) => void;
  searchDistrict: string;
  setSearchDistrict: (search: string) => void;

  // Selected District for Score Inspection
  selectedDistrictId: string;
  setSelectedDistrictId: (id: string) => void;

  // Selected Department for Department-Wise Data
  selectedDepartmentId: string;
  setSelectedDepartmentId: (id: string) => void;

  // Active Workflow Step
  activeWorkflowStep: number;
  setActiveWorkflowStep: (step: number) => void;

  // Dynamic Data & Loading States
  districts: DistrictData[];
  districtsSource: FeedSource;
  districtsFetchedAt: string | null;
  incidents: IncidentData[];
  incidentsSource: FeedSource;
  ocrFeed: OCRRecord[];
  ocrSource: FeedSource;
  sentimentFilter: string;
  setSentimentFilter: (sentiment: string) => void;
  isLoadingData: boolean;

  // Toast Notification
  toast: ToastNotification | null;
  setToast: (toast: ToastNotification | null) => void;

  // Dynamic API Actions
  fetchDistricts: () => Promise<void>;
  fetchIncidents: () => Promise<void>;
  fetchOcrFeed: () => Promise<void>;
  fetchAllData: () => Promise<void>;
  authorizeRebuttalApi: (
    incidentId: string,
    action?: 'authorize' | 'issue_advisory' | 'request_edits'
  ) => Promise<{ success: boolean; message: string }>;

  // Sidebar collapsed & mobile drawer states
  sidebarCollapsed: boolean;
  setSidebarCollapsed: (collapsed: boolean) => void;
  mobileMenuOpen: boolean;
  setMobileMenuOpen: (open: boolean) => void;
  copilotOpen: boolean;
  setCopilotOpen: (open: boolean) => void;
  isBigScreen: boolean;
  setIsBigScreen: (big: boolean) => void;
  toggleBigScreen: () => void;
}

// Internal sequence and timer tracking to debounce and prevent overlapping filter transitions
let filterRequestSeq = 0;
let filterTimeout: NodeJS.Timeout | null = null;
let inFlightCheckAuth: Promise<void> | null = null;

export const useDashboardStore = create<DashboardStore>((set, get) => ({
  // Authentication Defaults
  isAuthenticated: false,
  authInitialized: false,
  currentUser: null,
  authToken: null,
  userRole: 'dg_admin',

  login: (user: AuthUser, token?: string) => {
    try {
      localStorage.setItem('maha_auth_user', JSON.stringify(user));
      if (token) {
        localStorage.setItem('maha_auth_token', token);
      }
    } catch {}

    // Synchronize role and geographic constraints
    const defaultDivision = user.division === 'All Maharashtra' ? 'All Maharashtra' : user.division;
    const defaultDistrict = user.district === 'All' ? 'thane' : user.district.toLowerCase();

    set({
      isAuthenticated: true,
      authInitialized: true,
      currentUser: user,
      authToken: token || get().authToken,
      userRole: user.role,
      selectedDivision: defaultDivision,
      selectedDistrictId: defaultDistrict,
    });

    // Refresh dynamic data for this user's scope
    get().fetchAllData();
  },

  logout: async () => {
    try {
      await apiRequestRaw('/api/auth/logout', { method: 'POST' });
    } catch {}

    try {
      localStorage.removeItem('maha_auth_user');
      localStorage.removeItem('maha_auth_token');
    } catch {}

    set({
      isAuthenticated: false,
      authInitialized: true,
      currentUser: null,
      authToken: null,
      userRole: 'dg_admin',
      selectedDivision: 'All Maharashtra',
      districts: [],
      districtsSource: 'loading',
      incidents: [],
      incidentsSource: 'loading',
      ocrFeed: [],
      ocrSource: 'loading',
    });
  },

  checkAuth: async () => {
    if (inFlightCheckAuth) {
      return inFlightCheckAuth;
    }

    inFlightCheckAuth = (async () => {
      // Check via API with JWT verification (strict 12-hour TTL validation)
      try {
        const storedToken = typeof window !== 'undefined' ? localStorage.getItem('maha_auth_token') : null;
        const headers: Record<string, string> = {};
        if (storedToken) {
          headers['Authorization'] = `Bearer ${storedToken}`;
        }

        const res = await apiRequestRaw('/api/auth/me', { headers, retries: 0 });
        if (res.ok) {
          const data = await res.json();
          if (data.authenticated && data.user) {
            try {
              localStorage.setItem('maha_auth_user', JSON.stringify(data.user));
            } catch {}

            set({
              isAuthenticated: true,
              authInitialized: true,
              currentUser: data.user,
              authToken: storedToken || null,
              userRole: data.user.role,
              selectedDivision: data.user.division,
              selectedDistrictId: data.user.district === 'All' ? 'thane' : data.user.district.toLowerCase(),
            });
            get().fetchAllData();
            return;
          }
        } else if (res.status === 401) {
          // Explicit 401: JWT expired (>12-hour TTL) or signature invalid
          try {
            localStorage.removeItem('maha_auth_user');
            localStorage.removeItem('maha_auth_token');
          } catch {}
          set({ isAuthenticated: false, authInitialized: true, currentUser: null, authToken: null });
          return;
        }
      } catch {}

      // Fallback to localStorage only if network error occurred, while validating officer names
      try {
        const stored = localStorage.getItem('maha_auth_user');
        const storedToken = localStorage.getItem('maha_auth_token');
        if (stored && storedToken) {
          const user: AuthUser = JSON.parse(stored);
          if (
            user.name.includes('Chavan') ||
            user.name.includes('Sanjay') ||
            user.name.includes('Patil') ||
            user.name.includes('Deshmukh') ||
            user.name.includes('Shinde')
          ) {
            localStorage.removeItem('maha_auth_user');
            localStorage.removeItem('maha_auth_token');
          } else {
            if (user.username === 'admin' || user.name.includes('Gokhale')) {
              user.name = 'Kishor Gangurde';
              user.marathiName = 'किशोर गांगुर्डे';
              user.avatarInitials = 'KG';
              user.designation = 'Director General & KRA Nodal Officer, DGIPR Maharashtra';
              try { localStorage.setItem('maha_auth_user', JSON.stringify(user)); } catch {}
            }
            set({
              isAuthenticated: true,
              authInitialized: true,
              currentUser: user,
              authToken: storedToken,
              userRole: user.role,
              selectedDivision: user.division,
              selectedDistrictId: user.district === 'All' ? 'thane' : user.district.toLowerCase(),
            });
            get().fetchAllData();
            return;
          }
        }
      } catch {}

      set({ isAuthenticated: false, authInitialized: true, currentUser: null, authToken: null });
    })().finally(() => {
      inFlightCheckAuth = null;
    });

    return inFlightCheckAuth;
  },

  setUserRole: (role) => {
    set({ userRole: role });
    get().fetchAllData();
  },

  selectedNav: 'command-overview',
  setSelectedNav: (nav) => set({ selectedNav: nav }),
  language: 'en',
  setLanguage: (language) => set({ language }),

  selectedDivision: 'Konkan',
  setSelectedDivision: (selectedDivision) => set({ selectedDivision }),
  selectedPeriod: 'Last 7 days',
  setSelectedPeriod: (selectedPeriod) => {
    set({ selectedPeriod });
    get().fetchAllData();
  },
  searchDistrict: '',
  setSearchDistrict: (searchDistrict) => set({ searchDistrict }),

  selectedDistrictId: 'thane',
  setSelectedDistrictId: (selectedDistrictId) => set({ selectedDistrictId }),

  selectedDepartmentId: 'dept-agri',
  setSelectedDepartmentId: (selectedDepartmentId) => set({ selectedDepartmentId }),

  activeWorkflowStep: 3,
  setActiveWorkflowStep: (activeWorkflowStep) => set({ activeWorkflowStep }),

  districts: [],
  districtsSource: 'loading',
  districtsFetchedAt: null,
  incidents: [],
  incidentsSource: 'loading',
  ocrFeed: [],
  ocrSource: 'loading',
  sentimentFilter: 'All',
  isLoadingData: false,
  toast: null,
  setToast: (toast) => set({ toast }),

  setSentimentFilter: (sentimentFilter) => {
    set({ sentimentFilter });
    get().fetchOcrFeed();
  },

  fetchDistricts: async () => {
    const officer = get().currentUser;
    const { data, source } = await loadFeed<DistrictData>('/api/districts');
    if (get().currentUser !== officer) return;
    set({
      districts: data,
      districtsSource: source,
      districtsFetchedAt: source === 'unavailable' ? null : new Date().toISOString(),
    });
  },

  fetchIncidents: async () => {
    const officer = get().currentUser;
    const { data, source } = await loadFeed<IncidentData>('/api/crisis/incidents');
    if (get().currentUser !== officer) return;
    set({ incidents: data, incidentsSource: source });
  },

  fetchOcrFeed: async () => {
    const { currentUser: officer, sentimentFilter } = get();
    const { data, source } = await loadFeed<OCRRecord>(
      `/api/ocr/stream?sentiment=${encodeURIComponent(sentimentFilter)}`
    );
    if (get().currentUser !== officer) return;
    set({ ocrFeed: data, ocrSource: source });
  },

  fetchAllData: async () => {
    filterRequestSeq += 1;
    const currentSeq = filterRequestSeq;

    if (filterTimeout) {
      clearTimeout(filterTimeout);
      filterTimeout = null;
    }

    set({ isLoadingData: true });

    await Promise.all([
      get().fetchDistricts(),
      get().fetchIncidents(),
      get().fetchOcrFeed(),
      new Promise<void>((resolve) => {
        filterTimeout = setTimeout(() => {
          resolve();
        }, 350);
      }),
    ]);

    // Safeguard #4: Only conclude loading if this is still the most recent request sequence
    if (currentSeq === filterRequestSeq) {
      set({ isLoadingData: false });
    }
  },

  authorizeRebuttalApi: async (incidentId, action = 'authorize') => {
    const { currentUser, userRole } = get();
    try {
      const res = await apiRequestRaw(`/api/crisis/incidents/${incidentId}/action`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          action,
          username: currentUser?.username,
          role: userRole,
        }),
      });

      const result = await res.json();

      if (res.ok && result.success) {
        // Update local incidents state
        set((state) => ({
          incidents: state.incidents.map((inc) =>
            inc.id === incidentId ? result.data : inc
          ),
          toast: { message: result.message, type: 'success' },
        }));
        return { success: true, message: result.message };
      } else {
        set({
          toast: {
            message: result.message || 'Operation failed.',
            type: 'error',
          },
        });
        return { success: false, message: result.message };
      }
    } catch (err) {
      const msg = 'Network error while executing action.';
      set({ toast: { message: msg, type: 'error' } });
      return { success: false, message: msg };
    }
  },

  sidebarCollapsed: false,
  setSidebarCollapsed: (sidebarCollapsed) => set({ sidebarCollapsed }),
  mobileMenuOpen: false,
  setMobileMenuOpen: (mobileMenuOpen) => set({ mobileMenuOpen }),
  copilotOpen: false,
  setCopilotOpen: (open: boolean) => set({ copilotOpen: open }),
  isBigScreen: false,
  setIsBigScreen: (isBigScreen) => set({ isBigScreen }),
  toggleBigScreen: () => {
    const next = !get().isBigScreen;
    if (typeof document !== 'undefined') {
      if (next && !document.fullscreenElement) {
        document.documentElement.requestFullscreen().catch(() => {});
      } else if (!next && document.fullscreenElement) {
        document.exitFullscreen().catch(() => {});
      }
    }
    set({ isBigScreen: next });
  },
}));

