import TopBar from "@/components/v2/dashboard/TopBar";
import ProjectsPanel from "@/components/v2/dashboard/ProjectsPanel";
import MonitoringPanel from "@/components/v2/monitoring/MonitoringPanel";
import KnownProject from "@/components/v2/projects/KnownProject";
import { V2 } from "@/lib/v2/routes";

/** Monitoring: new-evidence signals, dashboard counts, and the decision report. */
export default async function MonitoringPage({ params }: { params: Promise<{ id: string }> }) {
  const { id: slug } = await params;
  return (
    <KnownProject id={slug}>
    <div className="flex min-w-0 flex-1">
      <ProjectsPanel activeId={slug} newLabel="New Projects" showWorkPackages />
      <div className="flex min-w-0 flex-1 flex-col">
        <TopBar current="Monitoring" trail={[{ label: "Projects", href: `${V2}/projects` }]} />
        <main className="flex w-full flex-col gap-5 px-4 pt-10 pb-16 sm:px-6 lg:px-10">
          <h1 className="text-2xl leading-[1.2] font-semibold tracking-[-0.02em] text-[#101D37] sm:text-[30px]">
            <span className="text-blue">Monitoring</span> &amp; Decision
          </h1>
          <MonitoringPanel id={slug} />
        </main>
      </div>
    </div>
    </KnownProject>
  );
}
