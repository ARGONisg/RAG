import { UploadCloud, ScanText, Loader2 } from "lucide-react";
import { DocumentProcessingJob } from "@/types";

interface EmptyStateProps {
  onUploadClick: () => void;
  onExampleClick?: (text: string) => void;
  hasDocument: boolean;
  processingJob?: DocumentProcessingJob | null;
}

export function EmptyState({
  onUploadClick,
  hasDocument,
  processingJob,
}: EmptyStateProps) {
  const isProcessing =
    !!processingJob &&
    ["queued", "checking_ocr", "running_ocr", "indexing"].includes(
      processingJob.status
    );

  if (isProcessing && processingJob) {
    const stageHeading =
      processingJob.status === "running_ocr"
        ? "Extracting Text via OCR..."
        : processingJob.status === "indexing"
          ? "Indexing Extracted Context..."
          : "Checking File for OCR...";

    return (
      <div className="h-full flex flex-col items-center justify-center p-8 max-w-[640px] mx-auto w-full">
        <div className="w-full bg-surface-01 border border-border-subtle rounded-2xl p-8 shadow-lg text-center relative overflow-hidden">
          {/* Animated OCR Scanner Icon */}
          <div className="relative w-16 h-20 mx-auto mb-5 rounded-xl bg-surface-02 border border-primary/40 flex items-center justify-center overflow-hidden shadow-[0_0_24px_rgba(255,107,0,0.15)]">
            <ScanText size={30} className="text-primary animate-pulse" />
            <div className="absolute left-1 right-1 h-0.5 bg-gradient-to-r from-transparent via-primary to-transparent shadow-[0_0_8px_#FF6B00] animate-ocr-scan" />
          </div>

          <div className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-primary/10 border border-primary/25 text-primary text-xs font-medium mb-3">
            <Loader2 size={12} className="animate-spin" />
            <span>Background OCR Pipeline</span>
          </div>

          <h2 className="text-2xl font-bold text-text-primary mb-2 tracking-tight">
            {stageHeading}
          </h2>
          <p className="text-sm text-text-secondary mb-6 truncate px-4">
            {processingJob.message || `Processing "${processingJob.filename}"...`}
          </p>

          {/* Animated Progress Bar */}
          <div className="w-full bg-surface-03 h-2.5 rounded-full overflow-hidden mb-3 relative">
            <div
              className="h-full bg-primary rounded-full transition-all duration-300 relative overflow-hidden"
              style={{ width: `${Math.max(8, processingJob.progressPercent)}%` }}
            >
              <div className="absolute inset-0 w-1/2 bg-gradient-to-r from-transparent via-white/35 to-transparent animate-ocr-shimmer" />
            </div>
          </div>

          <div className="flex items-center justify-between text-xs text-text-muted px-0.5">
            <span className="truncate max-w-[70%]">{processingJob.filename}</span>
            <span className="font-mono font-semibold text-text-secondary">
              {processingJob.progressPercent}%
            </span>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="h-full flex flex-col items-center justify-center p-8 max-w-[800px] mx-auto w-full">
      <div className="text-center w-full">
        <h2 className="text-3xl font-bold text-text-primary mb-4 tracking-tight animate-in fade-in slide-in-from-bottom-2 duration-300">
          What would you like to know about your document?
        </h2>
        <p className="text-lg text-text-secondary mb-8 animate-in fade-in slide-in-from-bottom-2 duration-300 delay-75 fill-mode-both">
          Upload a PDF or image and ask questions grounded in its extracted contents.
        </p>

        {!hasDocument && (
          <div className="animate-in fade-in slide-in-from-bottom-2 duration-300 delay-150 fill-mode-both flex justify-center">
            <button
              onClick={onUploadClick}
              className="flex items-center gap-2 bg-primary hover:bg-primary-hover text-text-primary px-8 py-3.5 rounded-xl font-medium transition-all duration-200 text-[15px] shadow-[0_2px_10px_rgba(255,107,0,0.2)] hover:shadow-[0_4px_16px_rgba(255,122,26,0.3)] hover:scale-[1.01] active:scale-[0.98]"
            >
              <UploadCloud size={18} />
              Upload Document or Image
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
