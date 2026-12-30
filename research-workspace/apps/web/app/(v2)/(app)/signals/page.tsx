import TopBar from "@/components/v2/dashboard/TopBar";
import GlobalSignalsPanel from "@/components/v2/monitoring/GlobalSignalsPanel";

/** Signals & Monitoring: new-evidence signals across every project. */
export default function SignalsPage() {
  return (
    <div className="flex min-w-0 flex-1 flex-col">
      <TopBar current="Signals & Monitoring" />
      <main className="flex w-full flex-col gap-5 px-4 pt-10 pb-16 sm:px-6 lg:px-10">
        <h1 className="text-2xl leading-[1.2] font-semibold tracking-[-0.02em] text-[#101D37] sm:text-[30px]">
          <span className="text-blue">Signals</span> &amp; Monitoring
        </h1>
        <GlobalSignalsPanel />
      </main>
    </div>
  );
}
