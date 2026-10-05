import ProjectDetailClient from "./client";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8750";

type Project = {
  id: string;
  name: string;
  status: string;
  storage_path: string;
};

export default async function ProjectDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  let project: Project | null = null;
  try {
    const res = await fetch(`${API}/projects/${id}`, { cache: "no-store" });
    if (res.ok) project = (await res.json()) as Project;
  } catch {
    // API offline — render the workspace with an empty header anyway
  }
  return (
    <>
      <h1>{project ? project.name : `Project ${id}`}</h1>
      {project && (
        <p className="placeholder">
          Storage: <code>{project.storage_path}</code>
        </p>
      )}
      <ProjectDetailClient projectId={id} />
    </>
  );
}
