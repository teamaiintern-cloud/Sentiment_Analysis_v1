import { Navigate, Route, Routes } from "react-router-dom";
import { LoginPage } from "./features/auth/LoginPage";
import { OverviewPage } from "./features/overview/OverviewPage";
import { FeedbackPage } from "./features/feedback/FeedbackPage";
import { HighlightsPage } from "./features/insights/HighlightsPage";
import { ObservationsPage } from "./features/insights/ObservationsPage";
import { ThemesPage } from "./features/insights/ThemesPage";
import { ImportPage } from "./features/sources/ImportPage";
import { SourcesPage } from "./features/sources/SourcesPage";
import { ProductsPage } from "./features/products/ProductsPage";
import { CompetitorsPage } from "./features/competitors/CompetitorsPage";
import { ReturnsPage } from "./features/returns/ReturnsPage";
import { PipelinePage } from "./features/pipeline/PipelinePage";
import { CurationPage } from "./features/curation/CurationPage";
import { TaxonomyPage } from "./features/settings/TaxonomyPage";
import { PrivacyPage } from "./features/settings/PrivacyPage";
import { SettingsPage } from "./features/settings/SettingsPage";
import { VoicePage } from "./features/voice/VoicePage";
import { AppShell } from "./layouts/AppShell";
import { AuthProvider, useAuth } from "./lib/auth/AuthContext";
import { FilterProvider } from "./lib/filters/FilterContext";
import { LoadingState } from "./components/ui/States";

function GuardedApp() {
  const { session, loading, notice, refresh, logout } = useAuth();
  if (loading) return <div className="page"><LoadingState label="Checking session…" /></div>;
  if (!session) return <LoginPage notice={notice} onLoggedIn={refresh} />;
  return (
    <FilterProvider>
      <AppShell session={session} onLogout={logout}>
        <Routes>
          <Route path="/" element={<Navigate to="/feedback" replace />} />
          <Route path="/overview" element={<OverviewPage />} />
          <Route path="/import" element={<ImportPage />} />
          <Route path="/voice" element={<VoicePage />} />
          <Route path="/feedback" element={<FeedbackPage />} />
          <Route path="/pipeline" element={<PipelinePage />} />
          <Route path="/privacy" element={<PrivacyPage />} />
          <Route path="/themes" element={<ThemesPage />} />
          <Route path="/observations" element={<ObservationsPage />} />
          <Route path="/highlights" element={<HighlightsPage />} />
          <Route path="/curation" element={<CurationPage />} />
          <Route path="/sources" element={<SourcesPage />} />
          <Route path="/products" element={<ProductsPage />} />
          <Route path="/returns" element={<ReturnsPage />} />
          <Route path="/competitors" element={<CompetitorsPage />} />
          <Route path="/taxonomy" element={<TaxonomyPage />} />
          <Route path="/settings" element={<SettingsPage session={session} />} />
          <Route path="*" element={<Navigate to="/feedback" replace />} />
        </Routes>
      </AppShell>
    </FilterProvider>
  );
}

export default function App() {
  return (
    <AuthProvider>
      <GuardedApp />
    </AuthProvider>
  );
}
