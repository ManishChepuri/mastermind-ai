import { FolderKanban } from 'lucide-react';

type ProjectOption = { id: string; name: string };

type Props = {
  projects: readonly ProjectOption[];
  selectedId: string | null | undefined;
  onSelect: (id: string) => void;
};

export default function ProjectPicker({ projects, selectedId, onSelect }: Props) {
  return projects.map(project => (
    <button
      key={project.id}
      type="button"
      aria-current={project.id === selectedId ? 'page' : undefined}
      className={`project-nav ${project.id === selectedId ? 'selected' : ''}`}
      onClick={() => onSelect(project.id)}
    >
      <FolderKanban size={15} aria-hidden="true" />
      <span>{project.name}</span>
    </button>
  ));
}
