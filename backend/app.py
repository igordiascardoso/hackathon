from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
import os
import json
import google.generativeai as genai
import hashlib
import glob
import subprocess
import shutil
from datetime import datetime

app = Flask(__name__)
CORS(app)

# ---------------- Configurações ----------------
GOOGLE_API_KEY = "apiaqui"
genai.configure(api_key=GOOGLE_API_KEY)

GITHUB_PAT = "apiaqui"
GITHUB_USERNAME = "igordiascardoso"
USE_LOCAL_INDEX = True

# Diretórios
REPO_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "repository")
GIT_REPOS_DIR = os.path.join(REPO_DIR, "git_repos")
API_INDEX_FILE = os.path.join(REPO_DIR, "api_index.json")
GEMINI_ANALYSIS_FILE = os.path.join(REPO_DIR, "api_analysis.json")
CATALOG_FILE = os.path.join(REPO_DIR, "api_catalog.txt")


# ---------------- Inicialização ----------------
def init_repository():
    os.makedirs(REPO_DIR, exist_ok=True)
    os.makedirs(GIT_REPOS_DIR, exist_ok=True)
    if not os.path.exists(API_INDEX_FILE):
        with open(API_INDEX_FILE, 'w') as f:
            json.dump({"apis": [], "last_update": "", "repos": []}, f)


# ---------------- GitHub ----------------
def get_repo_hash(repo_path):
    if not repo_path or not os.path.exists(repo_path):
        return None
    try:
        cmd = ['git', '-C', repo_path, 'rev-parse', 'HEAD']
        result = subprocess.run(cmd, capture_output=True, text=True)
        return result.stdout.strip()
    except Exception:
        return None


def clone_or_update_repo(repo_url):
    repo_name = repo_url.split('/')[-1].replace('.git', '')
    repo_path = os.path.join(GIT_REPOS_DIR, repo_name)
    try:
        subprocess.run(['git', 'config', '--global', 'credential.helper', 'store'], capture_output=True)
        with open(os.path.expanduser('~/.git-credentials'), 'w') as f:
            f.write(f'https://{GITHUB_PAT}:x-oauth-basic@github.com\n')

        if os.path.exists(repo_path):
            print(f"🔄 Atualizando repositório: {repo_name}")
            cmd = ['git', '-C', repo_path, 'pull']
            result = subprocess.run(cmd, capture_output=True, text=True)
            if result.returncode != 0:
                print(f"❌ Erro ao atualizar {repo_name}: {result.stderr}")
                return None
        else:
            print(f"⬇️ Clonando repositório: {repo_name}")
            cmd = ['git', 'clone', repo_url, repo_path]
            result = subprocess.run(cmd, capture_output=True, text=True)
            if result.returncode != 0:
                print(f"❌ Erro ao clonar {repo_name}: {result.stderr}")
                return None

        commit_hash = get_repo_hash(repo_path)
        return {
            "name": repo_name,
            "path": repo_path,
            "url": repo_url,
            "hash": commit_hash,
            "last_update": datetime.now().isoformat()
        }
    except Exception as e:
        print(f"❌ Erro no clone/update: {e}")
        return None


def get_github_repos():
    try:
        import requests
        headers = {
            'Authorization': f'token {GITHUB_PAT}',
            'Accept': 'application/vnd.github.v3+json'
        }
        url = 'https://api.github.com/user/repos?per_page=100'
        response = requests.get(url, headers=headers)
        if response.status_code != 200:
            url = f'https://api.github.com/users/{GITHUB_USERNAME}/repos?per_page=100'
            response = requests.get(url, headers=headers)
        repos = response.json()
        return [repo['clone_url'] for repo in repos]
    except Exception:
        return []


def update_all_repos(force_update=False):
    with open(API_INDEX_FILE, 'r') as f:
        index = json.load(f)

    if not force_update:
        last_update = index.get("last_update", "")
        today = datetime.now().strftime("%Y-%m-%d")
        if last_update.startswith(today):
            return index

    repo_urls = get_github_repos()
    existing_repos = {repo.get("url"): repo for repo in index.get("repos", [])}
    updated_repos, repos_changed = [], False

    for repo_url in repo_urls:
        if repo_url in existing_repos:
            current_hash = get_repo_hash(existing_repos[repo_url].get("path"))
            if current_hash and current_hash == existing_repos[repo_url].get("hash"):
                updated_repos.append(existing_repos[repo_url])
                continue
        repo_info = clone_or_update_repo(repo_url)
        if repo_info:
            updated_repos.append(repo_info)
            repos_changed = True

    if repos_changed or force_update:
        index["repos"] = updated_repos
        index["last_update"] = datetime.now().isoformat()
        with open(API_INDEX_FILE, 'w') as f:
            json.dump(index, f, indent=2)
        changed_repos = [repo for repo in updated_repos if repo.get("url") not in existing_repos or 
                         repo.get("hash") != existing_repos[repo.get("url")].get("hash")]
        if changed_repos:
            process_apis_from_repos(changed_repos)

    return index


# ---------------- Utils ----------------
def get_file_hash(file_path):
    with open(file_path, 'rb') as f:
        return hashlib.md5(f.read()).hexdigest()


def analyze_api_with_gemini(api_name, api_description, api_endpoints):
    try:
        genai.configure(api_key=GOOGLE_API_KEY)
        model = genai.GenerativeModel("gemini-1.5-flash")
        prompt = f"""
        Analise esta API e descreva seu propósito principal e funcionalidades de forma detalhada:

        Nome: {api_name}
        Descrição: {api_description}
        Endpoints: {', '.join(api_endpoints)}

        Responda com um JSON no seguinte formato:
        {{
            "propósito": "Descrição detalhada do propósito principal da API",
            "funcionalidades": [
                "Descrição da funcionalidade 1",
                "Descrição da funcionalidade 2"
            ],
            "categoria": "ecommerce | pagamento | autenticação | comunicação | dados | mídia | outro",
            "palavras_chave": ["palavra1", "palavra2", "palavra3"],
            "casos_de_uso": [
                "Caso de uso 1",
                "Caso de uso 2"
            ],
            "complexidade": "baixa | média | alta"
        }}
        """
        response = model.generate_content(prompt)
        result_text = response.text
        if "```json" in result_text:
            result_text = result_text.split("```json")[1].split("```")[0].strip()
        elif "```" in result_text:
            result_text = result_text.split("```")[1].split("```")[0].strip()
        return json.loads(result_text)
    except Exception as e:
        print(f"⚠️ Gemini falhou ({api_name}), fallback: {e}")
        return {
            "propósito": f"API para {api_name}",
            "funcionalidades": [f"Funcionalidades relacionadas a {api_name}"],
            "categoria": "outro",
            "palavras_chave": [w for w in api_name.lower().split() if len(w) > 3],
            "casos_de_uso": ["Uso geral"],
            "complexidade": "média"
        }


# ---------------- Processamento de APIs ----------------
def process_apis_from_repos(repos):
    api_file_patterns = ["**/*.json", "**/*.yaml", "**/*.yml"]
    api_files = []
    
    # Palavras-chave para identificar documentação de API (ampliadas)
    api_keywords = [
        "openapi", "swagger", "paths", "endpoints", "routes", "api", 
        "get", "post", "put", "delete", "patch", "http", "rest", 
        "request", "response", "parameters", "schema", "authentication",
        "url", "endpoint", "service", "method", "header", "body", "query",
        "token", "auth", "json", "xml", "data", "server", "client",
        "interface", "resource", "controller", "router", "route",
        # Adicionando mais palavras-chave para aumentar a detecção
        "id", "name", "title", "description", "version", "status", "code",
        "content", "type", "format", "default", "enum", "example", "value"
    ]
    
    # Padrões de estrutura comuns em documentos de API
    structure_patterns = [
        '"paths":', '"swagger":', '"openapi":', '"info":', '"host":', 
        '"basePath":', '"schemes":', '"consumes":', '"produces":', 
        '"parameters":', '"responses":', '"securityDefinitions":',
        '"url":', '"endpoint":', '"method":', '"type":', '"description":',
        '"required":', '"properties":', '"items":', '"$ref":', '"allOf":',
        '"anyOf":', '"oneOf":', '"not":', '"additionalProperties":',
        '"definitions":', '"components":', '"servers":', '"security":'
    ]

    print(f"🔍 Procurando APIs em {len(repos)} repositórios...")
    
    for repo in repos:
        repo_path = repo["path"]
        print(f"📂 Verificando repositório: {repo['name']}")
        for pattern in api_file_patterns:
            files = glob.glob(os.path.join(repo_path, pattern), recursive=True)
            print(f"   - Encontrados {len(files)} arquivos {pattern} em {repo['name']}")
            
            for file in files:
                try:
                    # Ignora arquivos em node_modules, dist, build, etc.
                    if any(folder in file for folder in ["node_modules", "dist", "build", ".git", "vendor"]):
                        continue
                        
                    # Considera TODOS os arquivos JSON como APIs, sem verificações adicionais
                    if file.endswith('.json'):
                        print(f"✅ Arquivo JSON encontrado: {file}")
                        api_files.append({
                            "file": file,
                            "repo": repo["name"],
                            "hash": get_file_hash(file)
                        })
                        continue
                        
                    # Verifica arquivos YAML/YML
                    if file.endswith('.yaml') or file.endswith('.yml'):
                        print(f"✅ Arquivo YAML encontrado: {file}")
                        api_files.append({
                            "file": file,
                            "repo": repo["name"],
                            "hash": get_file_hash(file)
                        })
                        continue
                        
                    with open(file, 'r', encoding='utf-8', errors='ignore') as f:
                        content = f.read().lower()
                        
                        # Verifica se o conteúdo contém palavras-chave de API
                        keyword_match = any(key in content for key in api_keywords)
                        
                        # Verifica se o conteúdo contém padrões estruturais de documentação de API
                        structure_match = any(pattern in content for pattern in structure_patterns)
                        
                        # Verifica se o arquivo está em um diretório que sugere documentação de API
                        path_match = any(folder in file.lower() for folder in ["/api/", "\\api\\", "/docs/", "\\docs\\", "/swagger/", "\\swagger\\"])
                        
                        # Verifica se o nome do arquivo sugere que é uma API
                        name_match = any(term in os.path.basename(file).lower() for term in ["api", "swagger", "openapi", "schema", "service", "endpoint"])
                        
                        if keyword_match or structure_match or path_match or name_match:
                            print(f"✅ API encontrada: {file}")
                            api_files.append({
                                "file": file,
                                "repo": repo["name"],
                                "hash": get_file_hash(file)
                            })
                except Exception as e:
                    print(f"❌ Erro ao processar arquivo {file}: {e}")
                    pass
                    
    print(f"🔍 Total de {len(api_files)} arquivos de API encontrados")

    for api_file in api_files:
        file_path = api_file["file"]
        file_name = f"{api_file['repo']}_{os.path.basename(file_path)}"
        target_path = os.path.join(REPO_DIR, file_name)
        try:
            shutil.copy2(file_path, target_path)
        except Exception:
            pass

    update_api_index()


def extract_api_info_from_file(api_file):
    """Extrai informações detalhadas de um arquivo de API (JSON ou YAML)"""
    file_path = os.path.basename(api_file)
    file_hash = get_file_hash(api_file)
    
    try:
        with open(api_file, 'r', encoding='utf-8', errors='ignore') as f:
            content = f.read()
            
            # Determina se é YAML ou JSON
            if api_file.endswith(('.yaml', '.yml')):
                import yaml
                try:
                    api_data = yaml.safe_load(content)
                except Exception as e:
                    print(f"❌ Erro ao processar YAML {api_file}: {e}")
                    return None
            else:
                try:
                    api_data = json.loads(content)
                except Exception as e:
                    print(f"❌ Erro ao processar JSON {api_file}: {e}")
                    return None
                    
        # Extrai informações básicas
        api_name = file_path
        api_description = ""
        api_version = "1.0"
        
        # Tenta extrair informações de diferentes formatos de API
        if isinstance(api_data, dict):
            # Formato OpenAPI/Swagger
            if "info" in api_data:
                info = api_data.get("info", {})
                api_name = info.get("title", api_name)
                api_description = info.get("description", "")
                api_version = info.get("version", "1.0")
            else:
                # Outros formatos possíveis
                api_name = api_data.get("name", api_name)
                api_description = api_data.get("description", "")
                api_version = api_data.get("version", "1.0")
        
        # Extrai endpoints
        endpoints = []
        
        # Tenta extrair endpoints no formato OpenAPI/Swagger
        if isinstance(api_data, dict) and "paths" in api_data:
            paths = api_data.get("paths", {})
            for path, methods in paths.items():
                if isinstance(methods, dict):
                    for method, details in methods.items():
                        if method.lower() in ["get", "post", "put", "delete", "patch", "options", "head"]:
                            endpoint = {
                                "path": path,
                                "method": method.upper(),
                                "description": details.get("summary", "") or details.get("description", ""),
                                "parameters": details.get("parameters", []),
                                "responses": details.get("responses", {})
                            }
                            endpoints.append(endpoint)
        # Tenta extrair endpoints de outros formatos
        elif "endpoints" in api_data and isinstance(api_data["endpoints"], list):
            endpoints = api_data["endpoints"]
        
        # Se não encontrou endpoints, tenta buscar por padrões comuns
        if not endpoints:
            # Busca por padrões como rotas, controllers, etc.
            for key, value in api_data.items():
                if isinstance(value, dict) and any(k.lower() in ["route", "url", "path", "endpoint"] for k in value.keys()):
                    endpoints.append({
                        "path": value.get("route", "") or value.get("url", "") or value.get("path", "") or key,
                        "method": value.get("method", "GET"),
                        "description": value.get("description", "")
                    })
                # Verifica se é um objeto com propriedades que parecem endpoints
                elif isinstance(value, dict) and any(k.lower() in ["get", "post", "put", "delete", "patch"] for k in value.keys()):
                    for method, endpoint_details in value.items():
                        if method.lower() in ["get", "post", "put", "delete", "patch"]:
                            endpoints.append({
                                "path": key,
                                "method": method.upper(),
                                "description": endpoint_details.get("description", "") if isinstance(endpoint_details, dict) else "",
                                "parameters": endpoint_details.get("parameters", []) if isinstance(endpoint_details, dict) else []
                            })
            
            # Se ainda não encontrou endpoints, tenta inferir a partir da estrutura do JSON
            if not endpoints and len(api_data.keys()) > 0:
                # Considera cada chave de primeiro nível como um possível endpoint
                for key in api_data.keys():
                    if not key.startswith('_') and key not in ["info", "components", "definitions", "schemas"]:
                        endpoints.append({
                            "path": f"/{key}",
                            "method": "GET",  # Assume GET como padrão
                            "description": f"Endpoint para {key}",
                            "parameters": []
                        })
        
        # Se não tem descrição, cria uma básica
        if not api_description and api_name:
            api_description = f"API para {api_name}"
            
            # Adiciona informações sobre endpoints se existirem
            if endpoints:
                methods = set(endpoint.get("method", "") for endpoint in endpoints)
                api_description += f" com {len(endpoints)} endpoints ({', '.join(methods)})"
        
        return {
            "file": file_path,
            "hash": file_hash,
            "name": api_name,
            "description": api_description,
            "version": api_version,
            "endpoints": endpoints,
            "source_file": api_file  # Adiciona o caminho do arquivo fonte
        }
    except Exception as e:
        print(f"❌ Erro ao extrair informações da API {api_file}: {e}")
        return None

def update_api_index(force_update=False):
    # Carrega o índice existente
    if not os.path.exists(API_INDEX_FILE):
        index = {"apis": [], "processed_files": {}, "repos": get_repos()}
    else:
        try:
            with open(API_INDEX_FILE, 'r') as f:
                index = json.load(f)
                if "apis" not in index:
                    index["apis"] = []
                if "repos" not in index:
                    index["repos"] = get_repos()
        except:
            index = {"apis": [], "processed_files": {}, "repos": get_repos()}
    
    # Limpa as APIs existentes se for forçar a atualização
    if force_update:
        index["apis"] = []
        
    if os.path.exists(GEMINI_ANALYSIS_FILE):
        with open(GEMINI_ANALYSIS_FILE, 'r') as f:
            try:
                api_analysis = json.load(f)
            except:
                api_analysis = {}
    else:
        api_analysis = {}

    # Busca arquivos JSON e YAML
    api_files = glob.glob(os.path.join(REPO_DIR, "*.json"))
    api_files.extend(glob.glob(os.path.join(REPO_DIR, "*.yaml")))
    api_files.extend(glob.glob(os.path.join(REPO_DIR, "*.yml")))
    api_files = [f for f in api_files if os.path.basename(f) not in ["api_index.json", "api_analysis.json"]]
    
    # Adiciona todos os arquivos JSON dos repositórios
    for repo in index.get("repos", []):
        repo_path = repo.get("path")
        if repo_path and os.path.exists(repo_path):
            print(f"📂 Processando JSONs do repositório: {repo.get('name', '')}")
            for root, dirs, files in os.walk(repo_path):
                # Ignora diretórios comuns que não contêm APIs
                if any(folder in root for folder in ["node_modules", "dist", "build", ".git", "vendor"]):
                    continue
                for file in files:
                    if file.endswith('.json'):
                        file_path = os.path.join(root, file)
                        file_name = f"{repo.get('name', 'repo')}_{file}"
                        target_path = os.path.join(REPO_DIR, file_name)
                        try:
                            shutil.copy2(file_path, target_path)
                            if target_path not in api_files:
                                api_files.append(target_path)
                        except Exception as e:
                            print(f"❌ Erro ao copiar arquivo: {e}")

    updated_apis = []
    print(f"🔄 Processando {len(api_files)} arquivos de API...")

    for api_file in api_files:
        print(f"📝 Extraindo informações de: {api_file}")
        api_info = extract_api_info_from_file(api_file)
        
        if not api_info:
            continue
            
        # Prepara texto dos endpoints para análise
        endpoints_text = []
        for endpoint in api_info.get("endpoints", []):
            if isinstance(endpoint, dict):
                method = endpoint.get("method", "")
                path = endpoint.get("path", "")
                description = endpoint.get("description", "")
                if method and path:
                    endpoint_text = f"{method} {path}"
                    if description:
                        endpoint_text += f": {description}"
                    endpoints_text.append(endpoint_text)

        # Analisa a API com o Gemini
        print(f"🧠 Analisando API com Gemini: {api_info.get('name', '')}")
        analysis = analyze_api_with_gemini(
            api_info["name"], api_info["description"], endpoints_text
        )
        analysis["hash"] = api_info["hash"]
        api_info["analysis"] = analysis
        api_analysis[api_info["name"]] = analysis
        print(f"✅ API processada com sucesso: {api_info.get('name', '')}")

        updated_apis.append(api_info)

    print(f"💾 Salvando índice com {len(updated_apis)} APIs...")
    index["apis"] = updated_apis
    with open(API_INDEX_FILE, 'w') as f:
        json.dump(index, f, indent=2)

    with open(GEMINI_ANALYSIS_FILE, 'w') as f:
        json.dump(api_analysis, f, indent=2)

    # Criar catálogo consolidado
    with open(CATALOG_FILE, 'w', encoding='utf-8') as f:
        f.write("# Catálogo de APIs\n\n")
        f.write("Este catálogo contém todas as APIs identificadas nos repositórios.\n\n")
        f.write("---\n\n")
        
        for api in updated_apis:
            analysis = api.get("analysis", {})
            f.write(f"# {api.get('name', 'Sem nome')}\n\n")
            f.write(f"**Descrição Original**: {api.get('description', 'Sem descrição')}\n\n")
            f.write(f"**Propósito Gemini**: {analysis.get('propósito', 'Não analisado')}\n\n")
            f.write(f"**Categoria**: {analysis.get('categoria', 'outro')}\n\n")
            f.write(f"**Palavras-chave**: {', '.join(analysis.get('palavras_chave', []))}\n\n")
            
            if 'funcionalidades' in analysis and analysis['funcionalidades']:
                f.write("**Funcionalidades**:\n")
                for func in analysis['funcionalidades']:
                    f.write(f"- {func}\n")
                f.write("\n")
            
            if 'casos_de_uso' in analysis and analysis['casos_de_uso']:
                f.write("**Casos de Uso**:\n")
                for caso in analysis['casos_de_uso']:
                    f.write(f"- {caso}\n")
                f.write("\n")
            
            if 'complexidade' in analysis:
                f.write(f"**Complexidade**: {analysis.get('complexidade')}\n\n")
            
            f.write("## Endpoints\n\n")
            for endpoint in api.get("endpoints", []):
                if isinstance(endpoint, dict):
                    f.write(f"### {endpoint.get('method', 'GET')} {endpoint.get('path', '/')}\n\n")
                    if endpoint.get('description'):
                        f.write(f"{endpoint.get('description')}\n\n")
                    
                    # Adiciona parâmetros se existirem
                    if endpoint.get('parameters') and isinstance(endpoint['parameters'], list) and len(endpoint['parameters']) > 0:
                        f.write("**Parâmetros**:\n")
                        for param in endpoint['parameters']:
                            if isinstance(param, dict):
                                param_name = param.get('name', 'param')
                                param_type = param.get('type', param.get('schema', {}).get('type', 'string')) if isinstance(param.get('schema'), dict) else 'string'
                                param_required = "Obrigatório" if param.get('required') else "Opcional"
                                param_desc = param.get('description', '')
                                f.write(f"- `{param_name}` ({param_type}, {param_required}): {param_desc}\n")
                        f.write("\n")
                    
                    # Adiciona respostas se existirem
                    if endpoint.get('responses') and isinstance(endpoint['responses'], dict) and len(endpoint['responses']) > 0:
                        f.write("**Respostas**:\n")
                        for status, response in endpoint['responses'].items():
                            if isinstance(response, dict):
                                resp_desc = response.get('description', '')
                                f.write(f"- `{status}`: {resp_desc}\n")
                        f.write("\n")
            
            f.write("\n---\n\n")

    print(f"✅ Índice de APIs atualizado com sucesso!")
    return index


# ---------------- Endpoints ----------------
@app.route('/api/search', methods=['POST'])
def search_apis():
    data = request.json
    query = data.get('query', '')
    if not query:
        return jsonify({"error": "Query is required"}), 400

    try:
        if not os.path.exists(API_INDEX_FILE):
            init_repository()

        update_api_index(force_update=False)

        # Busca global via Gemini
        if os.path.exists(CATALOG_FILE):
            try:
                with open(CATALOG_FILE, 'r', encoding='utf-8') as f:
                    catalog_content = f.read()

                # Carrega o índice para ter acesso a informações detalhadas
                with open(API_INDEX_FILE, 'r') as f:
                    index = json.load(f)
                    
                model = genai.GenerativeModel("gemini-1.5-flash")
                prompt = f"""
                Você é um assistente especializado em APIs. Sua tarefa é analisar o catálogo de APIs disponíveis e responder à pergunta do usuário de forma precisa e detalhada.
                
                Catálogo de APIs disponíveis:

                {catalog_content}

                Pergunta do usuário: "{query}"

                Instruções:
                1. Analise cuidadosamente a pergunta do usuário para entender o que ele está buscando
                2. Identifique as APIs mais relevantes para a pergunta
                3. Para cada API relevante, forneça detalhes sobre seus endpoints, métodos (GET, POST, etc.) e funcionalidades
                4. Explique como cada API pode ser utilizada para resolver o problema do usuário
                5. Se a pergunta for ambígua, considere múltiplas interpretações possíveis

                Responda apenas em JSON com o seguinte formato:
                {{
                  "interpretacao_pergunta": "Sua interpretação da pergunta do usuário",
                  "apis_relevantes": [
                    {{
                      "nome": "Nome da API",
                      "descricao": "Descrição detalhada da API",
                      "justificativa": "Explicação detalhada de por que esta API é relevante para a pergunta",
                      "endpoints_relevantes": [
                        {{
                          "path": "/caminho/do/endpoint",
                          "metodo": "GET/POST/etc",
                          "descricao": "O que este endpoint faz",
                          "como_usar": "Explicação de como usar este endpoint para resolver o problema"
                        }}
                      ],
                      "exemplo_uso": "Exemplo de como usar esta API para resolver o problema"
                    }}
                  ],
                  "recomendacao": "Sua recomendação final sobre qual API usar e como"
                }}
                """
                response = model.generate_content(prompt)
                response_text = response.text
                if "```json" in response_text:
                    response_text = response_text.split("```json")[1].split("```")[0].strip()
                elif "```" in response_text:
                    response_text = response_text.split("```")[1].split("```")[0].strip()
                
                try:
                    result = json.loads(response_text)
                    return jsonify(result)
                except json.JSONDecodeError as e:
                    print(f"⚠️ Erro ao decodificar JSON da resposta do Gemini: {e}")
                    print(f"Resposta recebida: {response_text}")
                    # Tenta criar um JSON válido a partir da resposta
                    result = {
                        "interpretacao_pergunta": query,
                        "apis_relevantes": [],
                        "recomendacao": "Não foi possível processar a resposta. Por favor, tente reformular sua pergunta."
                    }
                    return jsonify(result)

            except Exception as e:
                print(f"⚠️ Gemini falhou na busca: {e}")

        # fallback: retorna APIs cruas
        with open(API_INDEX_FILE, 'r') as f:
            index = json.load(f)
        return jsonify({"results": index.get("apis", []), "best_match": None})

    except Exception as e:
        return jsonify({"error": f"Erro na busca: {str(e)}"}), 500


@app.route('/api/update-repos', methods=['POST'])
def update_repositories():
    try:
        result = update_all_repos(force_update=True)
        repos_info = [repo.get("name", "desconhecido") for repo in result.get("repos", [])]
        return jsonify({"status": "success", "repos": repos_info})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/rebuild-catalog', methods=['POST'])
def rebuild_catalog():
    try:
        # Força a atualização do índice de APIs
        index = update_api_index(force_update=True)
        return jsonify({
            "status": "success",
            "message": "Catálogo de APIs reconstruído com sucesso",
            "apis": [api.get("name", "sem nome") for api in index.get("apis", [])]
        })
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/documentation/<path:api_file>', methods=['GET'])
def get_api_documentation(api_file):
    try:
        api_path = os.path.join(REPO_DIR, api_file)
        if not os.path.exists(api_path):
            return jsonify({"status": "error", "message": f"API não encontrada: {api_file}"}), 404
        with open(api_path, 'r', encoding='utf-8', errors='ignore') as f:
            try:
                api_data = json.load(f)
                documentation = {
                    "name": api_data.get("name", os.path.basename(api_file)),
                    "description": api_data.get("description", "Sem descrição"),
                    "version": api_data.get("version", "1.0"),
                    "endpoints": api_data.get("endpoints", []),
                    "file": api_file
                }
            except json.JSONDecodeError:
                documentation = {
                    "name": os.path.basename(api_file),
                    "description": "Arquivo não está em JSON",
                    "file": api_file,
                    "raw_content": f.read()
                }
        return jsonify({"status": "success", "documentation": documentation})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/')
def serve_frontend():
    frontend_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")
    return send_from_directory(frontend_dir, 'index.html')


if __name__ == '__main__':
    init_repository()
    app.run(debug=True, port=5000)
