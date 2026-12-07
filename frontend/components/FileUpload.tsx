import { UploadCloud } from "lucide-react";
import { useState, useRef } from "react";

interface FileUploadProps {
  onUploadStarted?: (filename: string, jobId: string) => void;
  onUploadSuccess: (filename: string, chunksIndexed: number, ocrUsed?: boolean) => void;
  onCancel?: () => void;
}

const ALLOWED_EXTENSIONS = [
  ".pdf",
  ".png",
  ".jpg",
  ".jpeg",
  ".webp",
  ".bmp",
  ".tiff",
  ".tif",
];

export function FileUpload({
  onUploadStarted,
  onUploadSuccess,
  onCancel,
}: FileUploadProps) {
  const [isDragging, setIsDragging] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const handleDragOver = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(true);
  };

  const handleDragLeave = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(false);
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(false);

    const file = e.dataTransfer.files?.[0];
    if (file) {
      processFile(file);
    }
  };

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) {
      processFile(file);
    }
  };

  const processFile = async (file: File) => {
    const dotIndex = file.name.lastIndexOf(".");
    const fileExtension = dotIndex >= 0 ? file.name.substring(dotIndex).toLowerCase() : "";

    if (!ALLOWED_EXTENSIONS.includes(fileExtension)) {
      setError("Please upload a PDF or an image (PNG, JPG, WEBP, BMP, TIFF).");
      return;
    }

    setError(null);
    setIsUploading(true);

    const formData = new FormData();
    formData.append("file", file);

    try {
      const apiBase = process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000";
      const response = await fetch(`${apiBase}/api/v1/documents/upload`, {
        method: "POST",
        body: formData,
      });

      if (!response.ok) {
        let errMessage = "Upload failed";
        try {
          const errData = await response.json();
          if (errData.detail) errMessage = errData.detail;
        } catch (_) {}
        throw new Error(errMessage);
      }

      const data = await response.json();
      if (data.status === "processing" && data.job_id && onUploadStarted) {
        onUploadStarted(data.filename, data.job_id);
      } else if (data.status === "success") {
        if (!data.chunks_indexed || data.chunks_indexed === 0) {
          setError("No readable text could be extracted from this file.");
          return;
        }
        onUploadSuccess(data.filename, data.chunks_indexed, !!data.ocr_used);
      } else {
        throw new Error("Upload returned unexpected status");
      }
    } catch (err: any) {
      setError(
        err?.message ||
          "Couldn't upload the file. Please check the file and try again."
      );
    } finally {
      setIsUploading(false);
    }
  };

  return (
    <div className="flex flex-col items-center justify-center p-8 bg-surface-02 border-2 border-dashed border-border-subtle rounded-xl max-w-md w-full mx-auto">
      {isUploading ? (
        <div className="text-center">
          <div className="w-12 h-12 border-4 border-primary border-t-transparent rounded-full animate-spin mx-auto mb-4"></div>
          <h3 className="text-lg font-medium text-text-primary">Uploading...</h3>
          <p className="text-sm text-text-secondary mt-2">
            Sending file to server before background OCR and indexing.
          </p>
        </div>
      ) : (
        <div
          className="relative text-center w-full h-full flex flex-col items-center justify-center"
          onDragOver={handleDragOver}
          onDragLeave={handleDragLeave}
          onDrop={handleDrop}
        >
          {isDragging && (
            <div className="absolute inset-[-2rem] z-10 flex flex-col items-center justify-center bg-surface-02/95 backdrop-blur-md rounded-xl border-2 border-primary border-dashed transition-all duration-200">
              <UploadCloud className="text-primary mb-4 animate-bounce" size={48} />
              <p className="text-primary font-semibold text-xl">Drop file here</p>
            </div>
          )}
          <UploadCloud className="mx-auto text-primary mb-4" size={48} />
          <h3 className="text-xl font-medium text-text-primary mb-2">
            Upload Document or Image
          </h3>
          <p className="text-sm text-text-secondary mb-2">
            Drag and drop a PDF or image here, or click below to browse.
          </p>
          <p className="text-xs text-text-muted mb-6">
            Supports PDFs (digital, scanned, or with diagrams) and PNG, JPG, WEBP, BMP, TIFF
          </p>

          <input
            type="file"
            accept=".pdf,.png,.jpg,.jpeg,.webp,.bmp,.tiff,.tif"
            className="hidden"
            ref={fileInputRef}
            onChange={handleFileChange}
          />
          <button
            onClick={() => fileInputRef.current?.click()}
            className="bg-surface-03 hover:bg-border-subtle text-text-primary border border-border-subtle px-6 py-2 rounded-lg font-medium transition-colors mb-2 w-full"
          >
            Choose File
          </button>
          {onCancel && (
            <button
              onClick={onCancel}
              className="text-sm text-text-muted hover:text-text-primary mt-4"
            >
              Cancel
            </button>
          )}
          {error && (
            <div className="mt-4 p-3 bg-red-900/20 border border-red-500/30 rounded-lg relative z-20 w-full">
              <p className="text-sm font-semibold text-red-400 mb-1">Upload Error</p>
              <p className="text-xs text-red-300">{error}</p>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
