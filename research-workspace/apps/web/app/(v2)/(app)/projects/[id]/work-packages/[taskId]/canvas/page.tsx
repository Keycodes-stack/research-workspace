import WorkPackageCanvas from "@/components/v2/projects/WorkPackageCanvas";

export default async function WorkPackageCanvasPage({ params }: { params: Promise<{ id: string; taskId: string }> }) {
  const { id, taskId } = await params;
  return <WorkPackageCanvas projectId={id} taskId={taskId} />;
}
